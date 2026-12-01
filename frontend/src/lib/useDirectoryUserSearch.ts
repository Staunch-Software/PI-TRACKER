import { useEffect, useState } from 'react';
import { api } from './api';
import type { DirectoryUser } from '../shared';

/**
 * Backs the mail-sending modals' To/CC autocomplete (type 2+ letters, matching tenant mail
 * users show up — same as Outlook's own people-picker). Debounced so it doesn't fire a request
 * per keystroke; returns [] (not an error) whenever the backend's directory search itself can't
 * find anything or isn't set up yet (missing Graph permission) — callers should treat an empty
 * result as "no suggestions", not a failure, and let the user fall back to typing the address
 * manually, same as before this existed.
 */
export function useDirectoryUserSearch(query: string) {
  const [results, setResults] = useState<DirectoryUser[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    const trimmed = query.trim();
    if (trimmed.length < 2) {
      setResults([]);
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    const timer = setTimeout(() => {
      api
        .get<DirectoryUser[]>(`/directory/users/search?q=${encodeURIComponent(trimmed)}`)
        .then((data) => {
          if (!cancelled) setResults(data);
        })
        .catch(() => {
          if (!cancelled) setResults([]);
        })
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [query]);

  return { results, loading };
}
