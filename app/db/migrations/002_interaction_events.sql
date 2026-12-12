CREATE TABLE public.interaction_events (
    id uuid PRIMARY KEY,
    installation_id uuid NOT NULL,
    type text NOT NULL CHECK (type IN ('category_opened', 'category_filtered', 'place_added')),
    category text NOT NULL,
    place_id text,
    occurred_at bigint NOT NULL CHECK (occurred_at >= 0),
    CHECK ((type = 'place_added') = (place_id IS NOT NULL))
);

CREATE INDEX interaction_events_installation_id_idx
    ON public.interaction_events (installation_id);
