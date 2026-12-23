"""small Hebrew / English lexicons for the rule-based entity layer (Author: Agam Cohen).

These lists are deliberately short and editable. The DictaBERT layer (dicta_ner) is what gives
real coverage; the rules here catch the common cases and work with no model installed.
"""
from __future__ import annotations

# Hebrew prefix letters that attach to a word: ו ה ב כ ל מ ש (and combinations like "ומה", "שב")
HEB_PREFIXES = "ובכלמשה"

FIRST_NAMES_HE = set("""
אבי אביב אביגיל אביטל אבישי אברהם אהרון אהוד אודי אודיה אופיר אופק אור אורי אוריה אורית אורן אורנה
אושרת איה איילת איל אילן אילנה אילת אימן איתי איתן אלון אלי אליאור אליה אליהו אלינור אלירן אלעד
אלעזר אמיר אמנון אסנת אסף אפרת אריאל אריה אריק אסתר בועז בן בנימין בתיה ברק גיא גיל גילה גלית
גל גלעד גבריאל דבורה דוד דודי דורית דורון דן דנה דני דניאל דניאלה הדס הדר הילה הלל ורד זאב זיו
חגית חגי חיים חן חנה חנן טל טליה טובה יאיר יגאל יהודה יהונתן יהושע יואב יובל יוסי יוסף יונתן יעל
יעקב יערה יצחק ירון ישראל יפית כרמל כרמית לאה לי ליאור ליאת לירון לימור מאיה מאיר מיה מיכאל מיכל
מירב מירי משה מתן נגה נדב נוי נועה נועם נחום ניר נטע נעמה נתן סיגל סיון עדי עדן עומר עופר עידו
עידן עמית ענבל ענת עמרי עזרא פנינה צבי ציפורה קרן רביב רבקה רוני רונית רון רועי רותם רות רחל
רינה רם רן רפאל שגיא שושנה שי שירה שירי שלום שלמה שמואל שמעון שני שקד שרה שרון תמר תומר תהילה
מוחמד אחמד עלי חסן חוסיין יוסוף מחמוד עומאר פאטמה מרים נור לילא סמיר ראמי כרים ח'אלד
""".split())

FIRST_NAMES_EN = set("""
Aaron Adam Alex Alexander Alice Amir Amit Amy Andrew Anna Ariel Avi Ben Benjamin Boaz Charles Chris
Daniel Dana Danny David Dina Eitan Eli Emily Emma Eran Erez Ethan Gal Gil Guy Hannah Ido Itai Itay
Jacob James Jane Jennifer Jessica John Jonathan Joseph Josh Karen Laura Lior Liat Linda Lisa Mark
Mary Maya Michael Michal Moshe Nadav Natalie Noa Noam Omer Oren Rachel Ran Robert Ron Roni Ruth Sara
Sarah Shai Shira Omri Noa Ronen Avi Yael Itamar Hila Keren Nir Ori Asaf Smith Tal Tamar Thomas Tom Tomer Uri Yael Yoav Yossi Yuval Agam
""".split())

# first names that are also everyday words / places ("שלום", "ישראל", "חן", "גל"...):
# accepted only with a title, a role word, an ID next to them, or a surname-looking second word
AMBIGUOUS_FIRST_HE = set("""
שלום ישראל חן טל גל דן רון אור שי בן לי נוי שקד עדן ורד כרמל גיל אביב אופק עומר ליאור הדר נגה
רות מאיר זיו אילן ארז דור ים סתיו שחר רז הלל ברק תמר שיר עמית נועם יובל יעל אושר
מתן נתן חיים עידן רם גיא אלון אורן
""".split())

SURNAMES_HE = set("""
ישראלי אשכנזי ספרדי תימני עיראקי פרסי טריפולי פולני רומני גרוזיני חלבי מרוקאי כורדי תוניסאי בבלי שאמי
כהן לוי מזרחי פרץ ביטון דהן אברהם פרידמן אגבריה מלכה אזולאי כץ יוסף דוד עמר אוחיון חדד גבאי
בן-דוד שפירא פרלמן רוזנברג גולדברג קליין שטרן אשכנזי בירנבאום ברגר וייס שושן אלון גרינברג
סויסה טל ויסמן חזן נחום בוזגלו אדלר ליבוביץ רבינוביץ קפלן זילברמן מימון אסולין עזרא
""".split())

# words that end a candidate name / are never part of one
STOP_HE = set("""
את של על עם אל לא כי גם או אם אך רק כל זה זו זאת אשר שהוא שהיא הוא היא הם הן אני אנחנו אתה את
יש אין היה היתה היו יהיה בין לבין מול לפני אחרי תחת אצל עד כדי בגלל למען ע"י ביום בשנת לחודש
ת"ז ת״ז ת.ז מס' מספר טלפון בטלפון דוא"ל בדוא"ל מייל רח' רחוב בע"מ בע״מ חברת חברה מר גב' עו"ד ד"ר
ושות' מחר היום אתמול עכשיו כעת השבוע בבוקר בערב אמר אמרה כתב כתבה ביקש ביקשה שלח שלחה נחתם נחתמה מאשר מאשרים להלן
""".split())

# titles before a name
TITLES_HE = ["מר", "גב'", "גב׳", "גברת", "עו\"ד", "עו״ד", "ד\"ר", "ד״ר", "פרופ'", "פרופ׳", "רו\"ח", "רו״ח",
             "השופט", "השופטת", "כב'", "כב׳", "מהנדס", "אדריכל"]
TITLES_EN = ["Mr.", "Mrs.", "Ms.", "Miss", "Dr.", "Prof.", "Adv.", "Mr", "Mrs", "Ms", "Dr"]

# role words followed by ":" and a name, as in legal documents ("התובע: ישראל ישראלי")
ROLE_WORDS_HE = ["התובע", "התובעת", "הנתבע", "הנתבעת", "המבקש", "המבקשת", "המשיב", "המשיבה",
                 "השוכר", "המשכיר", "המוכר", "הקונה", "הלקוח", "הלקוחה", "העובד", "העובדת",
                 "שם", "שם מלא", "שם הלקוח", "איש קשר", "מאת", "אל", "לכבוד", "החותם", "החותמת"]
ROLE_WORDS_EN = ["Name", "Full name", "Client", "Customer", "Contact", "From", "To", "Author",
                 "Plaintiff", "Defendant", "Tenant", "Landlord", "Signed", "Attn"]

CITIES_HE = [
    "תל אביב-יפו", "תל אביב יפו", "תל אביב", "ירושלים", "חיפה", "באר שבע", "ראשון לציון", "פתח תקווה",
    "פתח תקוה", "אשדוד", "נתניה", "חולון", "בני ברק", "רמת גן", "בת ים", "אשקלון", "רחובות", "הרצליה",
    "כפר סבא", "חדרה", "מודיעין", "רעננה", "לוד", "רמלה", "נצרת", "עכו", "אילת", "טבריה", "צפת",
    "קריית שמונה", "קרית שמונה", "קריית גת", "קרית גת", "קריית אתא", "קרית אתא", "קריית ביאליק",
    "גבעתיים", "הוד השרון", "רמת השרון", "ראש העין", "יבנה", "נס ציונה", "אור יהודה", "יהוד",
    "דימונה", "נהריה", "עפולה", "בית שמש", "אום אל-פחם", "סח'נין", "שפרעם", "טייבה", "רהט", "אריאל",
    "מעלה אדומים", "זכרון יעקב", "קיסריה", "גבעת שמואל", "קריית אונו", "קרית אונו", "אלעד", "ביתר עילית",
    "מודיעין עילית", "שדרות", "אופקים", "נתיבות", "ערד", "מצפה רמון", "כרמיאל", "מעלות", "יקנעם",
]
CITIES_EN = ["Tel Aviv", "Tel-Aviv", "Jerusalem", "Haifa", "Beer Sheva", "Be'er Sheva", "Rishon LeZion",
             "Petah Tikva", "Ashdod", "Netanya", "Holon", "Bnei Brak", "Ramat Gan", "Bat Yam", "Herzliya",
             "Kfar Saba", "Raanana", "Ra'anana", "Rehovot", "Modiin", "Eilat", "Nazareth", "Ashkelon",
             "New York", "London", "Paris", "Berlin", "San Francisco", "Boston", "Tokyo"]

STREET_WORDS_HE = ["רחוב", "רח'", "רח׳", "שדרות", "שד'", "שד׳", "דרך", "סמטת", "כיכר", "מבוא"]
STREET_WORDS_EN = ["Street", "St.", "Avenue", "Ave.", "Road", "Rd.", "Blvd", "Boulevard", "Lane"]

ORG_SUFFIXES_HE = ["בע\"מ", "בע״מ", "בעמ", "בע'מ"]
ORG_SUFFIXES_EN = ["Ltd.", "Ltd", "Limited", "Inc.", "Inc", "LLC", "L.L.C.", "Corp.", "Corp",
                   "Corporation", "GmbH", "PLC", "plc", "Co.", "LLP", "S.A.", "AG"]
ORG_HEADS_HE = ["חברת", "חב'", "חב׳", "קבוצת", "עמותת", "משרד", "בנק", "קרן", "רשת", "תאגיד", "מפעל"]
# Hebrew words that end an org name when walking backwards from בע"מ
ORG_BREAK_HE = set(["בין", "לבין", "עם", "של", "את", "ואת", "מול", "חברת", "החברה", "לחברת",
                    "מחברת", "בחברת", "ו", "או", "על", "אל", "אצל", "ע\"י", "הנתבעת", "המשכיר",
                    "התובעת", "הלקוח", "הספק"])

# words that follow "פרויקט" without being its name ("עבור פרויקט בלבד", "פרויקט כולל")
PROJECT_STOP_HE = set("""
בלבד כולו כולה כולל זו זאת אחר אחרת נוסף נוספת שלם בכללותו עצמו חדשה קודם הבא הנ"ל הנ״ל הנדון
במסגרת לפי של על עם או גם מול שלנו שלכם שלהם
""".split())

PROJECT_WORDS = ["פרויקט", "פרוייקט", "מיזם", "תוכנית", "Project", "project", "Operation", "מבצע"]

CURRENCY_AFTER = ["₪", "ש\"ח", "ש״ח", "שח", "שקלים", "שקל", "ש''ח", "NIS", "ILS", "דולר", "דולרים",
                  "אירו", "יורו", "USD", "EUR", "GBP", "ליש\"ט", "$", "€", "£"]
CURRENCY_BEFORE = ["₪", "$", "€", "£", "NIS", "ILS", "USD", "EUR", "GBP"]
MAGNITUDE = ["אלף", "אלפים", "מיליון", "מיליארד", "מיליוני", "K", "M", "B", "million", "billion",
             "thousand", "מליון", "מלש\"ח", "אש\"ח"]

MONTHS_HE = ["ינואר", "פברואר", "מרץ", "מרס", "אפריל", "מאי", "יוני", "יולי", "אוגוסט", "ספטמבר",
             "אוקטובר", "נובמבר", "דצמבר"]
MONTHS_EN = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
             "October", "November", "December", "Jan", "Feb", "Mar", "Apr", "Jun", "Jul", "Aug",
             "Sep", "Sept", "Oct", "Nov", "Dec"]
