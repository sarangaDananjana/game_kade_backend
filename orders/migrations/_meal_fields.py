"""Keep adopted SQLite FK index names intact when adding meal fields.

PostgreSQL uses Django's normal schema operations. SQLite's table rebuild for
non-null defaults would rename adopted indexes and break an older consolidation
rollback; simple columns can use native ADD/DROP COLUMN instead.
"""

from django.db import migrations


class AddMealField(migrations.AddField):
    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor != 'sqlite':
            return super().database_forwards(app_label, schema_editor, from_state, to_state)
        model = to_state.apps.get_model(app_label, self.model_name)
        field = model._meta.get_field(self.name)
        if not self.allow_migrate_model(schema_editor.connection.alias, model):
            return
        definition, params = schema_editor.column_sql(model, field, include_default=True)
        quote = schema_editor.quote_name
        schema_editor.execute(f'ALTER TABLE {quote(model._meta.db_table)} ADD COLUMN {quote(field.column)} {definition}', params)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor != 'sqlite':
            return super().database_backwards(app_label, schema_editor, from_state, to_state)
        model = from_state.apps.get_model(app_label, self.model_name)
        if self.allow_migrate_model(schema_editor.connection.alias, model):
            quote = schema_editor.quote_name
            column = model._meta.get_field(self.name).column
            schema_editor.execute(f'ALTER TABLE {quote(model._meta.db_table)} DROP COLUMN {quote(column)}')
