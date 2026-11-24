from django.contrib import admin

from accounts.models import User


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ("email", "role", "company", "is_active")
    list_filter = ("role", "company")
    search_fields = ("email", "name")
