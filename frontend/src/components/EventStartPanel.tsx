import { useEffect, useState } from "react";

import {
  listEventbriteEvents,
  refreshEventbriteEvents,
  selectEventbriteEvent,
  startManualEvent,
  type EventbriteEvent,
} from "../api";
import type { DemoState } from "../types";
import { EventFactsFields, publicEventFacts } from "./EventFactsFields";

export function EventStartPanel({ onStarted }: { onStarted: (state: DemoState) => void }) {
  const [entry, setEntry] = useState<"eventbrite" | "new">("eventbrite");
  const [events, setEvents] = useState<EventbriteEvent[] | null>(null);
  const [listUnavailable, setListUnavailable] = useState(false);
  const [cursor, setCursor] = useState<string | null>(null);
  const [complete, setComplete] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    void listEventbriteEvents().then((drafts) => {
      if (active) setEvents(drafts);
    }).catch(() => {
      if (active) setListUnavailable(true);
    });
    return () => { active = false; };
  }, []);

  async function act(operation: () => Promise<void>) {
    setBusy(true);
    setMessage(null);
    try {
      await operation();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "CivicLoop could not continue.");
    } finally {
      setBusy(false);
    }
  }

  async function refresh(loadMore = false) {
    const page = await refreshEventbriteEvents(loadMore && cursor ? cursor : undefined);
    setEvents((previous) => Array.from(new Map([
      ...(loadMore ? previous ?? [] : []), ...page.events,
    ].filter((event) => event.status === "draft").map((event) => [event.id, event])).values()));
    setCursor(page.next_cursor);
    setComplete(page.complete);
    setListUnavailable(false);
  }

  const drafts = events?.filter((event) => event.status === "draft") ?? [];

  return (
    <section className="event-start" id="events" aria-labelledby="event-start-title">
      <div>
        <h2 id="event-start-title">Events</h2>
      </div>
      <fieldset className="event-start__choices">
        <legend className="event-start__choice-label">Start or switch work</legend>
        <label>
          <input type="radio" name="event-entry" checked={entry === "eventbrite"} disabled={busy} onChange={() => { setEntry("eventbrite"); setMessage(null); }} />
          <span>Eventbrite drafts</span>
        </label>
        <label>
          <input type="radio" name="event-entry" checked={entry === "new"} disabled={busy} onChange={() => { setEntry("new"); setMessage(null); }} />
          <span>New event</span>
        </label>
      </fieldset>
      {message && <div className="inline-error" role="alert">{message}</div>}
      <div hidden={entry !== "new"}>
        <form className="event-start__manual" onSubmit={(formEvent) => {
          formEvent.preventDefault();
          const facts = publicEventFacts(formEvent.currentTarget);
          void act(async () => onStarted(await startManualEvent(facts)));
        }}>
          <p>Start a CivicLoop brief for a new event. Eventbrite draft creation happens after review.</p>
          <EventFactsFields disabled={busy} allowMissingSignupUrl />
          <button className="button button--secondary" disabled={busy} type="submit">Start manual brief</button>
        </form>
      </div>
      <div className="event-start__provider" hidden={entry !== "eventbrite"}>
        <div className="event-start__provider-heading">
          <p>Choose a draft to import into CivicLoop. Importing leaves the original draft intact.</p>
          <button className="button button--secondary" disabled={busy || (events === null && !listUnavailable)} onClick={() => void act(async () => refresh())} type="button">Refresh events</button>
        </div>
        <p role="status">{listUnavailable ? "CivicLoop could not load the draft list. Try refreshing events." : events === null ? "Loading Eventbrite drafts…" : complete ? "All accessible drafts have been loaded." : cursor ? "More drafts may be available." : "Refresh to browse accessible drafts."}</p>
        {cursor && <button className="button button--secondary" disabled={busy} onClick={() => void act(() => refresh(true))} type="button">Load more drafts</button>}
        {events !== null && drafts.length === 0 && <p>No Eventbrite events are available. Use New event to start a brief.</p>}
        {drafts.length > 0 && (
          <ul className="event-start__events">
            {drafts.map((event) => (
              <li key={event.id}>
                <div><strong>{event.title}</strong><span>{event.status} · {event.start_at ? new Date(event.start_at).toLocaleDateString() : "Date not set"}</span></div>
                <button className="button button--secondary" disabled={busy || !event.selectable} onClick={() => void act(async () => onStarted(await selectEventbriteEvent(event.id)))} type="button">{event.selectable ? "Use event" : "Unavailable"}</button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
