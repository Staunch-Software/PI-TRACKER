import type { DirectoryUser } from '../../shared';

interface Props {
  users: DirectoryUser[];
  /** Already-selected addresses — matched users are hidden from the suggestion list. */
  exclude: string[];
  onSelect: (email: string) => void;
}

/**
 * Tenant directory suggestion list for a mail modal's To/CC chip input. Rendered as the LAST
 * child inside the same `.pending-mail-chips-box` the chips/input already live in (that box is
 * already `position: relative` — see PendingItemsMailModal.css) so it sits below the whole box,
 * not just under the trailing input.
 *
 * Selection fires on `onMouseDown` with `preventDefault()`, not `onClick` — this is the standard
 * trick for a text-input-adjacent dropdown: `mousedown` fires before the browser would shift
 * focus off the input (which would otherwise fire the input's own `onBlur` commit-as-raw-text
 * handler first and race this selection).
 */
export function DirectoryAutocompleteDropdown({ users, exclude, onSelect }: Props) {
  const excludeLower = new Set(exclude.map((e) => e.toLowerCase()));
  const visible = users.filter((u) => u.mail && !excludeLower.has(u.mail.toLowerCase()));
  if (visible.length === 0) return null;

  return (
    <div className="directory-autocomplete-dropdown">
      {visible.map((u) => (
        <button
          key={u.mail}
          type="button"
          className="directory-autocomplete-item"
          onMouseDown={(e) => {
            e.preventDefault();
            onSelect(u.mail!);
          }}
        >
          <span className="directory-autocomplete-name">{u.displayName ?? u.mail}</span>
          {u.displayName && <span className="directory-autocomplete-mail">{u.mail}</span>}
        </button>
      ))}
    </div>
  );
}
