// Everything that depends on a specific site lives here.
// When a site changes its page, only this file should need an update.
//
// box     - the element the user types into
// send    - the site's send button
// resend  - how to send after the text was replaced: "form" (form.requestSubmit) or "button" (click send)
// checked - date the selectors were checked against the real page; null = not checked yet

globalThis.AG_SITES = [
  {
    app: "chatgpt",
    hosts: ["chatgpt.com", "chat.openai.com"],
    box: "form[data-chatgpt-composer] [contenteditable='true']",
    send: "form[data-chatgpt-composer] button[type='submit']",
    resend: "form",
    checked: "2026-12-13",
  },
  {
    app: "claude",
    hosts: ["claude.ai"],
    box: "div.ProseMirror[contenteditable='true']",      // NOT CHECKED
    send: "button[aria-label='Send message']",            // NOT CHECKED
    resend: "button",
    checked: null,
  },
  {
    app: "gemini",
    hosts: ["gemini.google.com"],
    box: "rich-textarea [contenteditable='true']",       // NOT CHECKED
    send: "button[aria-label='Send message']",            // NOT CHECKED
    resend: "button",
    checked: null,
  },
];

// Used when a site's own selector finds nothing: any element that behaves like a text box.
globalThis.AG_GENERIC_BOX = "[contenteditable='true'][role='textbox'], [contenteditable='true'], textarea";