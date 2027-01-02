-- Accounts Receivable tables for RBF ERP (rbf schema).
-- Apply via Supabase SQL editor / supabase db push.

create table if not exists rbf.ar_clients (
  id          uuid primary key default gen_random_uuid(),
  name        text not null,
  billing     text,
  shipping    text,
  created_at  timestamptz not null default now()
);

create table if not exists rbf.ar_invoices (
  id          uuid primary key default gen_random_uuid(),
  number      text not null,
  client_id   uuid references rbf.ar_clients(id) on delete set null,
  client_name text,
  billing     text,
  shipping    text,
  issued      date,
  due         date,
  notes       text,
  terms       text,
  status      text not null default 'open' check (status in ('open','paid')),
  created_at  timestamptz not null default now()
);

create table if not exists rbf.ar_invoice_items (
  id          uuid primary key default gen_random_uuid(),
  invoice_id  uuid not null references rbf.ar_invoices(id) on delete cascade,
  description text,
  qty         numeric(10,2) not null default 0,
  price       numeric(10,2) not null default 0,
  position    integer not null default 0
);

-- RLS: anon full access (RBF ERP has no auth; internal tool).
alter table rbf.ar_clients enable row level security;
alter table rbf.ar_invoices enable row level security;
alter table rbf.ar_invoice_items enable row level security;

drop policy if exists ar_clients_all on rbf.ar_clients;
create policy ar_clients_all on rbf.ar_clients for all to anon using (true) with check (true);
drop policy if exists ar_invoices_all on rbf.ar_invoices;
create policy ar_invoices_all on rbf.ar_invoices for all to anon using (true) with check (true);
drop policy if exists ar_items_all on rbf.ar_invoice_items;
create policy ar_items_all on rbf.ar_invoice_items for all to anon using (true) with check (true);

grant all on rbf.ar_clients, rbf.ar_invoices, rbf.ar_invoice_items to anon, authenticated;
