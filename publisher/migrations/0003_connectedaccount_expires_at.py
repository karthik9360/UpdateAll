from django.db import migrations, models


def _expiry_field(model):
    field = models.DateTimeField(null=True, blank=True)
    field.set_attributes_from_name("expires_at")
    field.model = model
    return field


def add_expiry_column_if_missing(apps, schema_editor):
    account_model = apps.get_model("publisher", "ConnectedAccount")
    table_name = account_model._meta.db_table
    with schema_editor.connection.cursor() as cursor:
        existing_columns = {
            column.name
            for column in schema_editor.connection.introspection.get_table_description(
                cursor, table_name
            )
        }
    if "expires_at" not in existing_columns:
        schema_editor.add_field(account_model, _expiry_field(account_model))


def remove_expiry_column_if_present(apps, schema_editor):
    account_model = apps.get_model("publisher", "ConnectedAccount")
    table_name = account_model._meta.db_table
    with schema_editor.connection.cursor() as cursor:
        existing_columns = {
            column.name
            for column in schema_editor.connection.introspection.get_table_description(
                cursor, table_name
            )
        }
    if "expires_at" in existing_columns:
        schema_editor.remove_field(account_model, _expiry_field(account_model))


class Migration(migrations.Migration):
    dependencies = [
        ("publisher", "0002_connectedaccount"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(
                    add_expiry_column_if_missing,
                    remove_expiry_column_if_present,
                )
            ],
            state_operations=[
                migrations.AddField(
                    model_name="connectedaccount",
                    name="expires_at",
                    field=models.DateTimeField(blank=True, null=True),
                )
            ],
        )
    ]
