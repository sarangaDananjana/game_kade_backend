"""Add blank policy text without rebuilding SQLite's adopted order table."""

from django.db import migrations, models


class AddPolicyField(migrations.AddField):
    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor != 'sqlite':
            return super().database_forwards(app_label, schema_editor, from_state, to_state)
        model = to_state.apps.get_model(app_label, self.model_name)
        field = model._meta.get_field(self.name)
        if not (isinstance(field, models.CharField) and field.blank and not field.null
                and not field.unique and not field.primary_key and not field.db_index):
            return super().database_forwards(app_label, schema_editor, from_state, to_state)
        if not self.allow_migrate_model(schema_editor.connection.alias, model):
            return
        # SQLite cannot remove a column default without rebuilding a table.
        # Keep the harmless empty-string default on these new blank fields.
        # Rebuilding would rename adopted FK indexes and collide with legacy
        # tables when the earlier consolidation migrations are reversed.
        quote = schema_editor.quote_name
        schema_editor.execute(
            f'ALTER TABLE {quote(model._meta.db_table)} ADD COLUMN '
            f'{quote(field.column)} {field.db_type(schema_editor.connection)} NOT NULL DEFAULT \'\''
        )
