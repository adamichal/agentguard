// Hebrew names for the closed lists of the contract (models.py). The keys are the contract values.
export const CATEGORIES = {
  NATIONAL_ID: "תעודת זהות", CREDIT_CARD: "כרטיס אשראי", IBAN: "IBAN", BANK_ACCOUNT: "חשבון בנק",
  PHONE: "טלפון", EMAIL: "אימייל", PERSON: "שם אדם", ORG: "ארגון", LOCATION: "מיקום", PROJECT: "פרויקט",
  AMOUNT: "סכום כספי", DATE: "תאריך", ORG_TERM: "מונח ארגוני", PROMPT_INJECTION: "הוראה זדונית (Prompt Injection)",
  HIDDEN_CONTENT: "תוכן מוסתר",
};
export const ACTIONS = {
  pseudonymize: "זהות בדויה (הפיך)", generalize: "הכללה (טווח)", redact: "השחרה", strip: "מחיקה",
  warn: "התרעה בלבד", ignore: "התעלמות",
};
export const SEVERITY = { low: "נמוכה", medium: "בינונית", high: "גבוהה" };
export const EVENT_TYPES = {
  risk_remediated: "הסיכון טופל", warning_ignored: "אזהרה התעלמה", risk_sent: "נשלח בלי אזהרה", unresolved: "לא נפתר",
};
export const RESPONSES = {
  approved: "אישר", edited: "ערך", sent_original: "שלח מקור", cancelled: "ביטל", none: "ללא תגובה", timeout: "חריגת זמן",
};
export const APPS = {
  chatgpt: "ChatGPT", claude: "Claude", gemini: "Gemini", chatgpt_desktop: "ChatGPT (שולחני)", claude_desktop: "Claude (שולחני)",
};
export const COVERAGE = { full: "מלא", partial: "חלקי", none: "אין" };
export const SCOPES = { device: "לכל המחשב", conversation: "לכל שיחה", job: "לכל שליחה" };

export const label = (map, key) => map[key] ?? key;
export const fmt = (iso) => (iso ? new Date(iso).toLocaleString("he-IL") : "—");
