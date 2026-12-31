from django.contrib.auth.views import LogoutView
from django.urls import path

from evals import views

handler403, handler404 = views.denied, views.missing

urlpatterns = [
    path("healthz", views.healthz, name="healthz"),
    path("login/", views.SignIn.as_view(), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("", views.home, name="home"),
    path("overview/", views.overview, name="overview"),
    path("searches/", views.searches, name="searches"),
    path("searches/rows/", views.search_rows, name="search_rows"),
    path("searches/<int:pk>/", views.search, name="search"),
    path("searches/<int:pk>/flag/", views.flag, name="flag"),
    path("searches/<int:pk>/hide/", views.hide, name="hide"),
    path("review/", views.review, name="review"),
    path("review/claim/", views.claim, name="claim"),
    path("review/<int:pk>/submit/", views.submit, name="submit"),
    path("review/<int:pk>/release/", views.release, name="release"),
    path("review/<int:pk>/renew/", views.renew, name="renew"),
    path("review/<int:pk>/report/", views.report, name="report"),
    path("disagreements/", views.disagreements, name="disagreements"),
    path("cases/<int:pk>/", views.case, name="case"),
    path("incidents/<int:pk>/", views.incident, name="incident"),
    path("regressions/", views.regressions, name="regressions"),
    path("regressions/new/", views.new_regression, name="new_regression"),
    path("regressions/<int:pk>/", views.regression, name="regression"),
    path("regressions/<int:pk>/export/", views.export_regression, name="export_regression"),
    path("system/", views.system, name="system"),
]
