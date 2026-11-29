#!/bin/sh
set -eu
case "${1:-plan}" in
  inventory)
    export PGPASSWORD="$(cat /run/secrets/backup_password)"
    exec psql -XAtq --no-password -v ON_ERROR_STOP=1 -h postgres-production -U ishchi_prod_backup -d ishchi_marketplace_production ;;
  erasures)
    export PGPASSWORD="$(cat /run/secrets/backup_password)"
    exec psql -XAtq --no-password -v ON_ERROR_STOP=1 -h postgres-production -U ishchi_prod_backup -d ishchi_marketplace_production -c "
      SELECT json_build_object('user_id', a.user_id, 'phone_hmac', a.phone_hash,
                               'media_keys', a.erased_media_keys, 'erased_at', a.created_at,
                               'confirmed', u.is_anonymized AND u.account_status='DELETED' AND NOT u.is_active)
      FROM public.accounts_deletion_audit a LEFT JOIN public.accounts_user u ON u.id=a.user_id
      ORDER BY a.created_at, a.id" ;;
  database)
    export PGPASSWORD="$(cat /run/secrets/backup_password)"
    exec pg_dump --no-password -Fc --no-owner --no-privileges -h postgres-production -p 5432 -U ishchi_prod_backup ishchi_marketplace_production ;;
  media)
    test -z "$(find /source ! -type d ! -type f -print -quit)"
    exec tar -C /source -cf - . ;;
  *) echo "Select database or media only during the approved maintenance window." ;;
esac
