// Everything that depends on a specific site lives here.
// When a site changes its page, only this file should need an update.
//
// box     - the element the user types into
// send    - the site's send button
// resend  - how to send after the text was replaced: "form" (form.requestSubmit) or "button" (click send)
// fileInput - optional site-specific file picker selector
// inject  - optional order for handing scanned files back to the site
// conversation - regex on location.pathname; group 1 is the conversation id (no match = a new chat, no id yet)
// answer - the AI's answer elements (tokens in them are turned back into the original values); NOT yet checked on the real pages
// checked - date the selectors were checked against the real page; null = not checked yet

globalThis.AG_SITES = [
  {
    app: "chatgpt",
    hosts: ["chatgpt.com"],
    // first alternative: signed-in page; second: signed-out / mobile page (a plain <textarea>)
    box: "form[data-chatgpt-composer] [contenteditable='true'], textarea[data-mobile-composer-prompt]",
    send: "form[data-chatgpt-composer] button[type='submit'], button[data-composer-submit]",
    resend: "form",
    answer: "[data-message-author-role='assistant'], [data-message-role='assistant']",   // the second: ChatGPT page, 24.12
    // /c/<id>, /uc/<id>, also /g/<gpt>/c/<id>. While a new chat is being created ChatGPT first shows /c/local-<...>: not the
    // chat's id yet (live run 29.12: the tokens were tied to that placeholder and the real id was taken for another chat).
    conversation: /\/(?:c|uc)\/(?!local-)([\w-]+)/,
    checked: "2026-12-13",
  },
  {
    app: "claude",
    hosts: ["claude.ai"],
    box: "[data-cds='Editor'][data-testid='chat-input'][contenteditable='true']",
    send: "button[data-testid='chat-input-send']",
    resend: "button",
    fileInput: "input[type='file'][data-testid='file-upload']",
    inject: ["input", "paste", "drop"],
    answer: ".font-claude-response, [data-is-streaming]",
    conversation: /\/chat\/([\w-]+)/,             // /chat/<id>; a new chat is /new
    checked: "2026-12-14",
  },
  {
    app: "gemini",
    hosts: ["gemini.google.com"],
    box: "rich-textarea .ql-editor[contenteditable='true'][role='textbox']",
    send: "[data-test-id='send-button-container'] button",
    resend: "button",
    inject: ["input", "paste", "drop"],
    answer: "model-response, message-content",
    conversation: /\/app\/([\w-]+)/,              // /u/<n>/app/<id>; a new chat is /u/<n>/app (the /u/<n> account part is ignored)
    checked: "2026-12-14",
  },
];

// Used when a site's own selector finds nothing: any element that behaves like a text box.
globalThis.AG_GENERIC_BOX = "[contenteditable='true'][role='textbox'], [contenteditable='true'], textarea";

// Used when a site's own `answer` selector finds nothing: the conversation area, without the side bar.
globalThis.AG_GENERIC_ANSWERS = "main, [role='main']";

// Used when a site's own `send` selector finds nothing, and only inside the form of a text box.
globalThis.AG_GENERIC_SEND = "#composer-submit-button, button[data-testid='send-button'], button[aria-label^='Send' i], " +
  "button[aria-label^='שלח'], button[aria-label^='שליח'], button[type='submit']";
