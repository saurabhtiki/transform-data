from django.urls import path

from . import views

app_name = "transform_data"
urlpatterns = [
    path("", views.home, name="home"),
    path("upload/", views.upload, name="upload"),
    path("upload/preview/", views.upload_preview, name="upload_preview"),
    path("upload/load/", views.upload_load, name="upload_load"),
    path("upload/fix/", views.upload_fix, name="upload_fix"),
    path("source/db/connect/", views.db_connect, name="db_connect"),
    path("source/db/load/", views.db_load, name="db_load"),
    path("source/api/fetch/", views.api_fetch, name="api_fetch"),
    path("table/remove/", views.remove_table, name="remove_table"),
    path("table/profile/", views.table_profile, name="table_profile"),
    path("start-over/", views.start_over, name="start_over"),
    path("step/pick/", views.step_picker, name="step_picker"),
    path("step/form/", views.step_form, name="step_form"),
    path("step/save/", views.step_save, name="step_save"),
    path("step/undo/", views.step_undo, name="step_undo"),
    path("steps/clear/", views.steps_clear, name="steps_clear"),
    path("formula/check/", views.formula_check, name="formula_check"),
    path("download/", views.download, name="download"),
    path("recipe/save/", views.recipe_save, name="recipe_save"),
    path("recipe/load/", views.recipe_load, name="recipe_load"),
    path("recipe/open/", views.recipe_open, name="recipe_open"),
    path("recipe/template/", views.recipe_template, name="recipe_template"),
]
