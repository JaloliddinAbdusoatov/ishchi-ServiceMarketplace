// Enable in a frontend build only after the direct-order backend is deployed.
export function directOrdersEnabled() {
  return import.meta.env.VITE_DIRECT_ORDERS_ENABLED === "true";
}
