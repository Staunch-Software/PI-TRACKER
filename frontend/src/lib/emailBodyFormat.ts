function escapeEmailHtml(str: string): string {
  return str
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/**
 * Formats plain-text paragraphs into HTML blocks matching the backend's
 * `_format_custom_email_body_html` helper so the live Preview tab mirrors
 * what gets emailed.
 */
export function formatPlainEmailBodyHtml(
  text: string,
  summaryTop = false,
): string {
  const trimmed = text.trim();
  if (!trimmed) return '';

  const paragraphs = trimmed
    .split(/\r?\n\s*\r?\n/)
    .map((para) =>
      para
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean)
        .map(escapeEmailHtml)
        .join('<br>'),
    )
    .filter(Boolean);

  if (paragraphs.length === 0) return '';

  if (summaryTop) {
    const inner = paragraphs
      .map(
        (p, idx) =>
          `<p style="margin:0 0 ${idx === paragraphs.length - 1 ? 0 : 10}px 0;">${p}</p>`,
      )
      .join('');
    return `<div style="max-width:960px;margin:0 auto 16px auto;padding:0 4px;font-size:14px;line-height:1.65;color:#0F172A;">${inner}</div>`;
  }

  return paragraphs
    .map(
      (p, idx) =>
        `<p style="margin:0 0 ${idx === paragraphs.length - 1 ? 16 : 12}px 0;">${p}</p>`,
    )
    .join('\n');
}
