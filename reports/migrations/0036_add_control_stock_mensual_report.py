# Generated manually for Control de Stock mensual

from django.db import migrations


def add_report(apps, schema_editor):
    ReportDefinition = apps.get_model("reports", "ReportDefinition")
    ReportWidget = apps.get_model("reports", "ReportWidget")
    from reports.services.control_stock_mensual_seed import seed_control_stock_mensual_report

    seed_control_stock_mensual_report(ReportDefinition, ReportWidget)


def remove_report(apps, schema_editor):
    ReportDefinition = apps.get_model("reports", "ReportDefinition")
    ReportWidget = apps.get_model("reports", "ReportWidget")
    ReportWidget.objects.filter(report__slug="control-stock-mensual").delete()
    ReportDefinition.objects.filter(slug="control-stock-mensual", empresa=None).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("reports", "0035_add_salidas_marca_superart_report"),
    ]

    operations = [
        migrations.RunPython(add_report, remove_report),
    ]
