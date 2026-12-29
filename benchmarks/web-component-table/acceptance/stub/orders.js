// The orders table of the demo pages, used by all three of them.
import './data-table.js';

// Also read by the server, which searches the same columns.
export const COLORS = { New: '#8a94a3', Packed: '#8b5cf6', Shipped: '#2f7de1', Delivered: '#1f9d61', Returned: '#d9632b' };
export const COLUMNS = [
  { field: 'id', header: 'Order' }, { field: 'customer', header: 'Customer' }, { field: 'country', header: 'Country' },
  { field: 'status', header: 'Status', type: 'status', choices: Object.keys(COLORS), colors: COLORS },
  { field: 'ordered', header: 'Ordered', type: 'date' }, { field: 'delivered', header: 'Delivered', type: 'date' }, { field: 'total', header: 'Total', type: 'number', decimals: 2 },
];
export const DETAIL = {
  field: 'shipments', name: 'Shipments',
  columns: [{ field: 'id', header: 'Shipment' }, { field: 'carrier', header: 'Carrier' }, { field: 'sent', header: 'Sent', type: 'date' }, { field: 'weight', header: 'Weight (kg)', type: 'number', decimals: 1 }],
  detail: { field: 'items', name: 'Items', columns: [{ field: 'id', header: 'Item' }, { field: 'product', header: 'Product' }, { field: 'quantity', header: 'Quantity', type: 'number' }, { field: 'price', header: 'Price', type: 'number', decimals: 2 }] },
};

export async function show(table, source) {
  Object.assign(table, { columns: COLUMNS, detail: DETAIL, name: 'Orders' });
  if (source !== 'server') { table.rows = await (await fetch('/api/all')).json(); return; }
  table.source = async choices => {
    const answer = await fetch(`/api/orders?${new URLSearchParams({ choices: JSON.stringify(choices) })}`);
    if (!answer.ok) throw new Error(answer.statusText);
    return answer.json();
  };
}
