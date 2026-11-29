-- READ-ONLY REVIEW ARTIFACT. Do not execute without exact-target/read-operation approval.
-- Run BEFORE orders/0005 under an authorized operator on ishchi_marketplace_local.
-- Save counts/row IDs and approved backup checkpoint outside Git; keep writers stopped.
BEGIN READ ONLY;
SELECT current_database(), session_user, current_user;
SELECT app, name FROM django_migrations WHERE app='orders' ORDER BY name;
SELECT status, count(*) FROM orders_service_order GROUP BY status ORDER BY status;
SELECT count(*) AS membership_count, min(id), max(id) FROM orders_service_order_assigned_workers;
SELECT count(*) AS reviews_count FROM reviews_review;
SELECT count(*) AS chat_messages_count FROM chat_message;
SELECT count(*) AS audit_count FROM django_admin_log;
SELECT count(*) AS account_count FROM accounts_user;
-- Must return zero rows. Do not delete conflicting history to make a preflight pass.
SELECT serviceorder_id, workerprofile_id, count(*)
FROM orders_service_order_assigned_workers GROUP BY serviceorder_id,workerprofile_id HAVING count(*)>1;
SELECT o.id,o.capacity,count(h.id) AS memberships FROM orders_service_order o
LEFT JOIN orders_service_order_assigned_workers h ON h.serviceorder_id=o.id
GROUP BY o.id HAVING count(h.id)>o.capacity;
-- Must return zero rows in a healthy baseline; migration preserves missing primary links if needed.
SELECT o.id,o.assigned_worker_id FROM orders_service_order o
WHERE o.assigned_worker_id IS NOT NULL AND NOT EXISTS (
 SELECT 1 FROM orders_service_order_assigned_workers h
 WHERE h.serviceorder_id=o.id AND h.workerprofile_id=o.assigned_worker_id);
SELECT id FROM orders_service_order WHERE status='COMPLETED' AND NOT EXISTS (
 SELECT 1 FROM orders_service_order_assigned_workers h WHERE h.serviceorder_id=orders_service_order.id);
COMMIT;
