-- Idempotent: safe to run again. Paste into the Supabase SQL editor, or tests apply it.

create table if not exists users (
  id         bigint generated always as identity primary key,
  phone      text not null unique,
  created_at timestamptz not null default now()
);

create table if not exists categories (
  id         bigint generated always as identity primary key,
  user_id    bigint not null references users (id),
  name       text not null check (btrim(name) <> ''),
  is_other   boolean not null default false,
  deleted_at timestamptz,
  unique (id, user_id)  -- target of expenses' (category_id, user_id) foreign key
);
create unique index if not exists categories_live_name
  on categories (user_id, lower(name)) where deleted_at is null;
create unique index if not exists categories_one_other
  on categories (user_id) where is_other;

-- The category's picture on the dashboard (added 24 Dec 2026): a name from app/dashboard/icons.py, null = picked
-- from the category's name. The live database also has a `color` column from an earlier design; nothing reads it.
alter table categories add column if not exists icon text;
update categories set icon = 'other' where is_other and icon is null;

create table if not exists expenses (
  id            bigint generated always as identity primary key,
  user_id       bigint not null references users (id),
  category_id   bigint not null,
  amount_paise  bigint not null check (amount_paise > 0),
  label         text not null,
  spent_on      date not null,
  source        text not null check (source in ('text', 'voice', 'dashboard')),
  raw_message   text,
  transcript    text,
  wa_message_id text,  -- the user's WhatsApp message
  reply_wa_id   text,  -- the bot's confirmation; chat corrections find their batch by it
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now(),
  deleted_at    timestamptz,
  -- an expense can only point at a category of the same user
  foreign key (category_id, user_id) references categories (id, user_id)
);
create index if not exists expenses_user_day on expenses (user_id, spent_on);
create index if not exists expenses_reply on expenses (reply_wa_id);

create table if not exists processed_messages (
  wa_message_id text primary key,
  user_id       bigint not null references users (id),
  created_at    timestamptz not null default now()
);

create table if not exists login_tokens (
  token_hash text primary key,  -- sha256 hex; the raw token is never stored
  user_id    bigint not null references users (id),
  expires_at timestamptz not null,
  used_at    timestamptz
);

-- Supabase serves the public schema over its REST API. RLS with no policies
-- blocks that API; the app connects as the table owner, which RLS does not limit.
alter table users              enable row level security;
alter table categories         enable row level security;
alter table expenses           enable row level security;
alter table processed_messages enable row level security;
alter table login_tokens       enable row level security;
