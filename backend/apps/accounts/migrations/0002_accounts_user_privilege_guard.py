"""Enforce PostgreSQL least-privilege guard on accounts_user privileged columns."""
from django.db import migrations


SQL_INSTALL = """
CREATE FUNCTION public.ishchi_accounts_user_privilege_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    v_owner oid;
BEGIN
    SELECT nspowner INTO v_owner FROM pg_namespace WHERE nspname = 'public';
    IF pg_has_role(current_user, v_owner, 'MEMBER')
       OR EXISTS (SELECT 1 FROM pg_roles WHERE rolname = current_user AND rolsuper) THEN
        RETURN NEW;
    END IF;

    IF TG_OP = 'INSERT' THEN
        IF NEW.is_staff IS TRUE OR NEW.is_superuser IS TRUE OR NEW.role = 'ADMIN' THEN
            RAISE EXCEPTION 'Runtime role cannot create privileged or ADMIN accounts'
                USING ERRCODE = '42501';
        END IF;
    ELSIF TG_OP = 'UPDATE' THEN
        IF NEW.is_staff IS DISTINCT FROM OLD.is_staff
           OR NEW.is_superuser IS DISTINCT FROM OLD.is_superuser
           OR NEW.role IS DISTINCT FROM OLD.role
           OR NEW.is_staff IS TRUE
           OR NEW.is_superuser IS TRUE
           OR NEW.role = 'ADMIN' THEN
            RAISE EXCEPTION 'Runtime role cannot modify privileged attributes or ADMIN accounts'
                USING ERRCODE = '42501';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER ishchi_accounts_user_privilege_guard
    BEFORE INSERT OR UPDATE ON public.accounts_user
    FOR EACH ROW EXECUTE FUNCTION public.ishchi_accounts_user_privilege_guard();
"""


def install_guard(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(SQL_INSTALL, params=None)


def uninstall_guard(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("DROP TRIGGER IF EXISTS ishchi_accounts_user_privilege_guard ON public.accounts_user;")
        schema_editor.execute("DROP FUNCTION IF EXISTS public.ishchi_accounts_user_privilege_guard();")


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(install_guard, uninstall_guard),
    ]
