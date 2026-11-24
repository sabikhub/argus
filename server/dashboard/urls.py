from django.urls import path

from dashboard.views import auth, company, overview

app_name = "dashboard"

urlpatterns = [
    path("login", auth.login_view, name="login"),
    path("logout", auth.logout_view, name="logout"),
    path("switch-company", company.switch_company, name="switch_company"),
    path("", overview.overview, name="overview"),
]
