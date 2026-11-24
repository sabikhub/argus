from django.contrib import admin

from monitoring.models import ActivityEvent, Employee, KeystrokeBlock, ScreenText, Session, WindowsAccount

admin.site.register(Employee)
admin.site.register(WindowsAccount)
admin.site.register(Session)
admin.site.register(ActivityEvent)
admin.site.register(KeystrokeBlock)
admin.site.register(ScreenText)
