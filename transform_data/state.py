"""One user's work, in memory only: the uploaded tables, the step list and its result.

    store = registry.for_request(request, create=True)[0]
    store.add_upload(...)          # data_core loads the file, the rows become a pandas table
    store.add_step(step)           # checked, run, kept only if it works
    store.result                   # every table after all steps: what the user downloads

Uploaded tables are kept as they came in; the result is always worked out again from them,
so "undo the last step" is exact.
"""

import ipaddress
import logging
import os
import socket
import tempfile
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field

from data_core.api_fetch import ApiLimits, ApiRequest, fetch_json, safe_url
from data_core.databases import (
    Limits,
    Server,
    Table,
    check_select,
    check_server,
    list_tables,
    open_sqlite,
    reading,
)
from data_core.fixes import FixRejected, bad_values, convert_column
from data_core.frames import dataset_frame
from data_core.loading import (
    EXCEL_TYPES,
    JSON_TYPES,
    SheetPreview,
    UploadRejected,
    load_file,
    load_rows,
    preview_file,
)
from data_core.store import MB, Dataset, DataStore, StoreRegistry

from .engine.exceptions import TransformError
from .engine.pipeline import (
    StepOutcome,
    TransformStep,
    append_step,
    apply_steps_with_report,
    input_names,
    remove_last_step,
    replace_last_step,
    validate_step,
)
from .engine.template import PipelineTable
from .engine.workspace import NamedFrame, name_key, suggest_frame_name

logger = logging.getLogger(__name__)

SESSION_KEY = "transform_data_store"
PENDING_MINUTES = 10  # how long a database connection (or a checked file) waits for "Load"
PREVIEW_TOP = 10  # rows shown from the top of a file before loading …
PREVIEW_BOTTOM = 5  # … and from the bottom (e.g. a Total row)
GONE_MESSAGE = (
    f"These files are no longer waiting (after {PENDING_MINUTES} minutes, or other files "
    "were picked since). Pick the files again."
)


def _expired(made_at: float) -> bool:
    return time.monotonic() - made_at > PENDING_MINUTES * 60


@dataclass
class PendingSource:
    """A database the user connected to but hasn't loaded tables from yet. In memory only:
    it holds the password (or the SQLite file), so it never goes into the session."""

    label: str  # "erp on 192.168.1.20" or "shop.sqlite"
    tables: list[Table]
    server: Server | None = None
    sqlite_bytes: bytes | None = field(default=None, repr=False)
    made_at: float = field(default_factory=time.monotonic)
    # Sent with the tick list, so "Load" can't read from a database connected since.
    source_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    @property
    def expired(self) -> bool:
        return _expired(self.made_at)


@dataclass
class PendingFile:
    """A picked file waiting for "Load", with its first and last rows (none for JSON)."""

    name: str
    data: bytes = field(repr=False)
    previews: list[SheetPreview] = field(default_factory=list)

    @property
    def is_excel(self) -> bool:
        return os.path.splitext(self.name)[1].lower() in EXCEL_TYPES


@dataclass
class PendingFiles:
    """Files the user picked and is checking (header row, rows to skip). In memory only."""

    files: list[PendingFile]
    made_at: float = field(default_factory=time.monotonic)
    upload_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    @property
    def expired(self) -> bool:
        return _expired(self.made_at)


@dataclass
class StagedLoad:
    """Files loaded into DuckDB but not added yet: some columns are mostly numbers (or
    dates) with a few odd values, and the user decides about those first."""

    datasets: list[Dataset]
    made_at: float = field(default_factory=time.monotonic)
    staged_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    @property
    def expired(self) -> bool:
        return _expired(self.made_at)


@dataclass
class ColumnFix:
    """One mixed column on the fix screen."""

    key: str  # form field name: "fix-<dataset number>-<column position>"
    dataset: Dataset
    column: str
    kind: str  # what it mostly is: "number", "date" or "boolean"
    bad_values: list[tuple[str, int]]  # each odd value, how many times

    @property
    def file_name(self) -> str:
        return self.dataset.source_file.replace(" › ", " - ")

    @property
    def kind_words(self) -> str:
        """ "numbers", "dates" or "yes / no values", for the fix screen."""
        return {"number": "numbers", "date": "dates", "boolean": "yes / no values"}[self.kind]


class StepRefused(Exception):
    """The step can't be added. The message is shown to the user as it is."""


class TransformStore(DataStore):
    def __init__(self, memory_mb: int | None = None):
        super().__init__(memory_mb)
        self.uploads: dict[str, NamedFrame] = {}  # name → table, in upload order
        self.steps: list[TransformStep] = []
        self.result: dict[str, NamedFrame] = {}  # every table after all steps
        self.outcomes: list[StepOutcome] = []
        self._pending: PendingSource | None = None
        self._pending_files: PendingFiles | None = None
        self._staged: StagedLoad | None = None
        # The tables a loaded recipe expects, to show what is still missing.
        self.recipe_tables: list[PipelineTable] = []

    # ---------- tables ----------

    def add_upload(self, file_name: str, data) -> list[str]:
        """Load a CSV / Excel / JSON file (one table per sheet or JSON list). Returns the new
        table names. Raises data_core.loading.UploadRejected with a plain message."""
        with self.lock:
            return self._add_datasets(load_file(self, file_name, data), _file_label)

    # ---------- files: check rows, load, fix odd values ----------

    def preview_upload(self, files: list[tuple[str, bytes]]) -> tuple[PendingFiles, list[str]]:
        """The first and last rows of each CSV / Excel file, to pick the header row and the
        rows to skip. Keeps the files until "Load". Returns them, plus an error for each file
        that can't be read (e.g. "a.txt: Only CSV, XLSX … can be uploaded.")."""
        self.forget_staged()
        kept, errors = [], []
        for name, data in files:
            suffix = os.path.splitext(name)[1].lower()
            try:
                previews = (
                    []  # JSON: no rows to pick; load_file checks it
                    if suffix in JSON_TYPES
                    else preview_file(self, name, data, top=PREVIEW_TOP, bottom=PREVIEW_BOTTOM)
                )  # (preview_file also refuses other file types with a plain message)
            except UploadRejected as error:  # data-core logged it
                errors.append(f"{name}: {error}")
                continue
            kept.append(PendingFile(name=name, data=data, previews=previews))
        pending = PendingFiles(files=kept)
        self._set_pending_files(pending if kept else None)
        return pending, errors

    @property
    def pending_files(self) -> PendingFiles | None:
        if self._pending_files is not None and self._pending_files.expired:
            self._set_pending_files(None)
        return self._pending_files

    def _set_pending_files(self, pending: PendingFiles | None) -> None:
        with self.lock:
            self._pending_files = pending
            self.refresh_memory()  # the waiting files count towards memory

    def load_pending_files(
        self, upload_id: str, rows: dict[tuple[int, int], tuple[int | None, int]]
    ) -> list[tuple[str, list[str]]] | None:
        """Load the checked files. rows[(file number, sheet number)] = (header row, rows to
        skip at the bottom), as picked on the preview. All or nothing.
        Returns [(file name, its table names)], or None when some columns need a fix first
        (see `fixes()`, then `finish_staged`). Raises UploadRejected."""
        with self.lock:  # checked inside the lock, so a double click can't load twice
            pending = self.pending_files
            if pending is None or pending.upload_id != upload_id:
                logger.info("File load refused: the checked files are gone or replaced")
                raise UploadRejected(GONE_MESSAGE)
            self.forget_staged()
            loaded: list[Dataset] = []
            try:
                for number, file in enumerate(pending.files):
                    header_row, skip_bottom = _row_options(file, number, rows)
                    try:
                        loaded += load_file(
                            self,
                            file.name,
                            file.data,
                            header_row=header_row,
                            skip_bottom=skip_bottom,
                        )
                    except UploadRejected as error:
                        raise UploadRejected(f"{file.name}: {error}") from error
                staged = StagedLoad(datasets=loaded)
                needs_fixes = bool(self._fixes_of(staged))
            except BaseException:
                self._drop_datasets(loaded)  # the files stay, so the user can pick again
                raise
            self._set_pending_files(None)
            if needs_fixes:
                self._staged = staged
                self.refresh_memory()
                return None
            return self._add_staged(staged)

    @property
    def staged(self) -> StagedLoad | None:
        if self._staged is not None and self._staged.expired:
            self.forget_staged()
        return self._staged

    def fixes(self) -> list[ColumnFix]:
        """The mixed columns of the staged files, with their odd values."""
        staged = self.staged
        return self._fixes_of(staged) if staged else []

    def _fixes_of(self, staged: StagedLoad) -> list[ColumnFix]:
        found = []
        for dataset_number, dataset in enumerate(staged.datasets):
            for position, column in enumerate(dataset.columns):
                if column.mixed and column.mixed_kind:
                    found.append(
                        ColumnFix(
                            key=f"fix-{dataset_number}-{position}",
                            dataset=dataset,
                            column=column.name,
                            kind=column.mixed_kind,
                            bad_values=bad_values(self, dataset, column.name, limit=8),
                        )
                    )
        return found

    def finish_staged(self, staged_id: str, choices: dict[str, str]) -> list[tuple[str, list[str]]]:
        """Fix the odd values as chosen (choices[fix.key] = "blank", "zero" or "keep"), then
        add the tables. Raises UploadRejected, or FixRejected: then the staged files are kept
        so the user can choose again (columns already fixed stay fixed)."""
        with self.lock:  # checked inside the lock, so a double click can't add twice
            staged = self.staged
            if staged is None or staged.staged_id != staged_id:
                logger.info("Fix refused: the staged files are gone or replaced")
                raise UploadRejected(GONE_MESSAGE)
            for fix in self._fixes_of(staged):
                choice = choices.get(fix.key, "blank")
                if choice == "keep":
                    continue
                try:
                    convert_column(self, fix.dataset, fix.column, bad_values=choice)
                except FixRejected as error:  # data-core logged it
                    raise FixRejected(f"{fix.column}: {error}") from error
            self._staged = None
            return self._add_staged(staged)

    def forget_staged(self) -> None:
        with self.lock:
            staged, self._staged = self._staged, None
            if staged is not None:
                self._drop_datasets(staged.datasets)

    def _add_staged(self, staged: StagedLoad) -> list[tuple[str, list[str]]]:
        """Add every staged table: [(file name, its table names)], in file order."""
        try:
            names = self._add_datasets(staged.datasets, _file_label, run=False)
        finally:
            self._run()
        by_file: dict[str, list[str]] = {}
        for dataset, name in zip(staged.datasets, names, strict=True):
            by_file.setdefault(dataset.source_file.split(" › ", 1)[0], []).append(name)
        return list(by_file.items())

    def _drop_datasets(self, datasets: list[Dataset]) -> None:
        for dataset in datasets:
            if dataset.dataset_id in self.datasets:
                self.remove_dataset(dataset.dataset_id)

    def add_api(self, request: ApiRequest, rows_at: str, limits: ApiLimits) -> list[str]:
        """Fetch JSON from a web API (one table per JSON list). Raises UploadRejected."""
        address = safe_url(request.url)  # no ?query part: it may hold a key
        file_name = f"{address.rsplit('/', 1)[-1] or 'api'}.json"  # …/users → users.json

        def label_of(dataset) -> str:
            part = dataset.source_file.split(" › ", 1)
            return f"api: {address}" + (f" - {part[1]}" if len(part) > 1 else "")

        reply = fetch_json(request, limits)
        with self.lock:
            return self._add_datasets(load_file(self, file_name, reply, rows_at=rows_at), label_of)

    # ---------- databases: connect, pick tables, load ----------

    def connect_server(
        self, server: Server, limits: Limits, block_internal: bool = True
    ) -> list[Table]:
        """List a live server's tables and keep the connection details until "Load"."""
        check_server(server, limits)
        check_db_host(server.host, block_internal, limits.allowed_hosts)
        tables = list_tables(server, limits)
        self._set_pending(PendingSource(label=server.label, tables=tables, server=server))
        return tables

    def connect_sqlite(self, file_name: str, data: bytes, limits: Limits) -> list[Table]:
        """List a SQLite file's tables and keep the file until "Load"."""
        with _sqlite_reader(data, limits) as reader:
            tables = reader.tables()
        self._set_pending(PendingSource(label=file_name, tables=tables, sqlite_bytes=data))
        return tables

    @property
    def pending(self) -> PendingSource | None:
        if self._pending is not None and self._pending.expired:
            self._set_pending(None)
        return self._pending

    def forget_pending(self) -> None:
        self._set_pending(None)

    def _set_pending(self, source: PendingSource | None) -> None:
        with self.lock:
            self._pending = source
            self.refresh_memory()  # a waiting SQLite file counts towards memory

    def load_from_database(
        self,
        source_id: str,
        picks: list[str],
        query: str,
        limits: Limits,
        block_internal: bool = True,
    ) -> list[str]:
        """Load the ticked tables and the optional query from the connected database.
        All or nothing: on an error the tables loaded so far are dropped and the connection
        is kept, so the user can fix the query and press Load again. Raises UploadRejected."""
        with self.lock:  # checked inside the lock, so a double click can't load twice
            return self._load_from_database(source_id, picks, query, limits, block_internal)

    def _load_from_database(
        self, source_id: str, picks: list[str], query: str, limits: Limits, block_internal: bool
    ) -> list[str]:
        source = self.pending
        if source is None:
            raise UploadRejected(
                f"The database connection was closed (after {PENDING_MINUTES} minutes or "
                "a restart). Connect again."
            )
        if source.source_id != source_id:
            logger.info("Database load refused: the list is from an older connection")
            raise UploadRejected(
                f"You connected to {source.label} since this list was shown. "
                "Connect again to pick tables from this database."
            )
        by_name = {table.name: table for table in source.tables}
        chosen = [by_name[name] for name in dict.fromkeys(picks) if name in by_name]
        query = query.strip()
        if query:
            query = check_select(query)
        if not chosen and not query:
            raise UploadRejected("Tick at least one table, or write a query.")
        # (table name, what the label shows, the SELECT that reads it)
        reads = [(table.name.rsplit(".", 1)[-1], table.name, table.select) for table in chosen]
        if query:
            reads.append(("query", "query", query))
        if source.server is not None:  # the name may point somewhere else since Connect
            check_db_host(source.server.host, block_internal, limits.allowed_hosts)
        names: list[str] = []
        with self._reader(source, limits) as reader:
            try:
                for name, shown, select in reads:
                    headers, rows = reader.rows(select)
                    label = f"sql: {source.label} - {shown}"
                    dataset = load_rows(self, name, label, headers, rows)
                    names += self._add_datasets([dataset], lambda _d, lb=label: lb, run=False)
            except Exception:
                for name in names:
                    self.uploads.pop(name, None)
                raise
            finally:
                self._run()
        self.forget_pending()
        return names

    @staticmethod
    def _reader(source: PendingSource, limits: Limits):
        if source.server is not None:
            return reading(source.server, limits)
        return _sqlite_reader(source.sqlite_bytes or b"", limits)

    def _add_datasets(self, datasets, label_of, run: bool = True) -> list[str]:
        """Turn data-core datasets into pandas tables. Call while holding `lock`."""
        names = []
        try:
            # Read every table before removing any: removing a JSON list also removes its
            # child tables (e.g. orders → orders – items).
            frames = [(dataset, dataset_frame(self, dataset)) for dataset in datasets]
        finally:
            # The rows now live in pandas; DuckDB was only needed to read the data.
            self._drop_datasets(datasets)
        for dataset, frame in frames:
            taken = [*self.uploads, *self.result]
            name = suggest_frame_name(dataset.name, taken)
            self.uploads[name] = NamedFrame(
                name=name, frame=frame, origin="upload", source_label=label_of(dataset)
            )
            names.append(name)
        if run:
            self._run()
        return names

    def remove_upload(self, name: str) -> None:
        """Remove an uploaded table. Refused while a step reads it."""
        with self.lock:
            key = name_key(name)
            for number, step in enumerate(self.steps, start=1):
                if key in {name_key(used) for used in input_names(step)}:
                    logger.info("Remove refused: step %s uses %s", number, name)
                    raise StepRefused(
                        f"Step {number} uses “{name}”. Undo the steps that use it first."
                    )
            self.uploads = {held: t for held, t in self.uploads.items() if name_key(held) != key}
            self._run()

    def table(self, name: str) -> NamedFrame | None:
        key = name_key(name)
        return next((t for held, t in self.result.items() if name_key(held) == key), None)

    # ---------- steps ----------

    def add_step(self, step: TransformStep) -> StepOutcome:
        """Check and run a new last step. Kept only if it runs; else StepRefused."""
        with self.lock:
            failed = self.failed
            if failed is not None:  # e.g. a recipe step that can't run on these tables
                message = (
                    f"Step {failed.index + 1} can't run ({failed.message}). "
                    "Undo the steps from there, or upload the missing table, then add new steps."
                )
                logger.info("Step refused, an earlier step fails: %s", failed.message)
                raise StepRefused(message)
            return self._try_steps(append_step(self.steps, step), base=self.result, step=step)

    def replace_last(
        self, step: TransformStep, before_last: dict[str, NamedFrame] | None = None
    ) -> StepOutcome:
        """Swap the last step. `before_last` = tables_before_last(), if the caller has it."""
        with self.lock:
            if before_last is None:
                before_last = self._result_of(self.steps[:-1])
            return self._try_steps(replace_last_step(self.steps, step), base=before_last, step=step)

    def undo_last(self) -> None:
        with self.lock:
            self.steps = remove_last_step(self.steps)
            if not self.steps:
                self.recipe_tables = []  # no recipe step left that needs them
            self._run()

    def load_steps(self, steps: list[TransformStep]) -> list[StepOutcome]:
        """Use a recipe's steps on the tables loaded now. Steps that can't run are kept, and
        the outcomes say which one stopped and why."""
        with self.lock:
            self.steps = list(steps)
            self._run()
            return self.outcomes

    def clear_steps(self) -> None:
        with self.lock:
            self.steps = []
            self.recipe_tables = []
            self._run()

    def tables_before_last(self) -> dict[str, NamedFrame]:
        """The tables as they were before the last step (what "Edit last step" works on)."""
        with self.lock:
            return self._result_of(self.steps[:-1])

    @property
    def failed(self) -> StepOutcome | None:
        """The step that stopped the run, if one did (only after loading a recipe)."""
        return next((outcome for outcome in self.outcomes if not outcome.ok), None)

    # ---------- internals ----------

    def _result_of(self, steps: list[TransformStep]) -> dict[str, NamedFrame]:
        result, _ = apply_steps_with_report(self.uploads, steps)
        return result

    def _try_steps(
        self, steps: list[TransformStep], base: dict[str, NamedFrame], step: TransformStep
    ) -> StepOutcome:
        try:
            validate_step(step, base)
        except TransformError as error:
            logger.info("Step refused: %s", error)
            raise StepRefused(str(error)) from error
        result, outcomes = apply_steps_with_report(self.uploads, steps)
        last = outcomes[-1] if outcomes else None
        if last is None or not last.ok or len(outcomes) < len(steps):
            message = last.message if last else "The step could not run."
            logger.info("Step failed on the data: %s", message)
            raise StepRefused(message)
        needed = self._frames_bytes(result)
        if needed > self.memory_limit_bytes:
            logger.warning(
                "Step refused: needs %s MB, limit %s MB",
                needed // MB,
                self.memory_limit_bytes // MB,
            )
            raise StepRefused(
                f"This step would need about {needed // MB:,} MB, more than the "
                f"{self.memory_limit_bytes // MB:,} MB allowed per user. Filter rows or remove "
                "columns first (a join on a repeated value can multiply rows)."
            )
        self.steps, self.result, self.outcomes = steps, result, outcomes
        self.refresh_memory()
        return last

    def _run(self) -> None:
        self.result, self.outcomes = apply_steps_with_report(self.uploads, self.steps)
        self.refresh_memory()

    def refresh_memory(self) -> None:
        """DuckDB's memory plus the pandas tables (and a waiting SQLite file) held for this
        user."""
        super().refresh_memory()
        self.memory_used_bytes += self._frames_bytes(self.result)
        pending = getattr(self, "_pending", None)
        if pending is not None and pending.sqlite_bytes:
            self.memory_used_bytes += len(pending.sqlite_bytes)
        files = getattr(self, "_pending_files", None)
        if files is not None:
            self.memory_used_bytes += sum(len(file.data) for file in files.files)

    def _frames_bytes(self, result: dict[str, NamedFrame]) -> int:
        """Memory of the uploaded tables plus `result`'s tables (each table counted once)."""
        frames = {id(t.frame): t.frame for t in [*self.uploads.values(), *result.values()]}
        return sum(int(frame.memory_usage(deep=True).sum()) for frame in frames.values())

    def close(self) -> None:
        with self.lock:
            self.uploads, self.result, self.steps, self.outcomes = {}, {}, [], []
            self._pending = self._pending_files = self._staged = None
            self.recipe_tables = []
        super().close()  # closes DuckDB, staged tables and all


def _file_label(dataset: Dataset) -> str:
    """ "sales.xlsx - Jan": the label the recipe code reads file and sheet from."""
    return dataset.source_file.replace(" › ", " - ")


def _row_options(file: PendingFile, number: int, rows: dict):
    """load_file's header_row / skip_bottom for one file: plain numbers for a CSV, {sheet: n}
    for Excel; None / 0 for JSON, or where nothing was picked."""
    if not file.previews:
        return None, 0
    if not file.is_excel:
        return rows.get((number, 0), (None, 0))
    header_rows, skip_rows = {}, {}
    for sheet_number, preview in enumerate(file.previews):
        header_row, skip_bottom = rows.get((number, sheet_number), (None, 0))
        if header_row is not None:
            header_rows[preview.name] = header_row
        if skip_bottom:
            skip_rows[preview.name] = skip_bottom
    return header_rows or None, skip_rows or None


def check_db_host(host: str, block_internal: bool, allowed_hosts: tuple[str, ...]) -> None:
    """Refuse a database host inside the network (192.168.x, 10.x, localhost …) when
    block_internal is on, unless the host is in allowed_hosts. Raises UploadRejected."""
    if not block_internal or host.lower() in {name.lower() for name in allowed_hosts}:
        return
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, None)}
    except (socket.gaierror, UnicodeError) as error:
        logger.info("Database host not found: %s (%s)", host, error)
        raise UploadRejected(f"The server “{host}” was not found. Check the host name.") from error
    for address in addresses:
        if not ipaddress.ip_address(address.split("%")[0]).is_global:
            logger.warning("Database address refused: %s → %s", host, address)
            raise UploadRejected(
                f"“{host}” is an address inside the network or on this server, which is not "
                "allowed. Ask the administrator to add it to the allowed database hosts."
            )


@contextmanager
def _sqlite_reader(data: bytes, limits: Limits):
    """Open SQLite bytes read-only. SQLite needs a real file, so a temporary one is written
    and always deleted afterwards."""
    with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False) as handle:
        handle.write(data)
    try:
        with open_sqlite(handle.name, limits) as reader:
            yield reader
    finally:
        try:
            os.unlink(handle.name)
        except OSError as error:  # e.g. still locked on Windows; the OS temp clean-up gets it
            logger.warning("Could not delete the temporary SQLite file: %s", error)


registry = StoreRegistry(TransformStore, SESSION_KEY)
