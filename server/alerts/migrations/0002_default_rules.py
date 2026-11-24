from django.db import migrations


def forwards(apps, schema_editor):
    from alerts.defaults import ensure_default_rules

    Company = apps.get_model("companies", "Company")
    AlertRule = apps.get_model("alerts", "AlertRule")
    for company in Company.objects.all():
        ensure_default_rules(company, rule_model=AlertRule)


class Migration(migrations.Migration):
    dependencies = [("alerts", "0001_initial"), ("companies", "0001_initial")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
