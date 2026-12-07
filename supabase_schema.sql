-- Optional Supabase table for Phase 3 & Phase 4 (Outreach History, Follow-ups, Replies).
-- If not created in Supabase yet, the app automatically falls back to email_sent_history.csv.

CREATE TABLE IF NOT EXISTS public.outreach_history (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    recruiter_name text NOT NULL DEFAULT '',
    recruiter_email text NOT NULL,
    role text NOT NULL DEFAULT '',
    post_url text NOT NULL DEFAULT '',
    candidate text NOT NULL DEFAULT '',
    email_sent_status text NOT NULL DEFAULT 'sent',
    timestamp timestamptz NOT NULL DEFAULT now(),
    subject text NOT NULL DEFAULT '',
    message_id text NOT NULL DEFAULT '',
    followup_count integer NOT NULL DEFAULT 0,
    last_followup_at timestamptz NULL,
    replied integer NOT NULL DEFAULT 0,
    job_description text NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_outreach_history_email_candidate
    ON public.outreach_history (lower(recruiter_email), lower(candidate));
