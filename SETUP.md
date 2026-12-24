# הרצת AgentGuard על המחשב

**מה צריך מראש:** Windows, Python 3.12 ומעלה (3.11 לא עובד), Node.js, Git ודפדפן Chrome. כל הפקודות רצות ב-PowerShell מתיקיית הריפו (`agentguard`).

## קיצור: הכול בפקודה אחת
אחרי `git clone`, מתוך תיקיית הריפו:
```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```
הסקריפט מתקין, מפעיל שרת, קונסולה וסוכן, מחבר את הסוכן לשרת ורושם את התוסף. נשאר רק לטעון את התוסף ב-Chrome (שלב 5, סעיפים 2–4). לעצירה: `.\start.ps1 -Stop`. השלבים שלמטה הם אותו דבר ידנית.

## שלב 0: התקנה (פעם אחת)
```powershell
git clone https://github.com/adamichal/agentguard.git
cd agentguard
py -3.13 -m venv .venv      # או py -3.12; גרסה 3.12 ומעלה בלבד
.venv\Scripts\activate
pip install -e contracts
pip install -r requirements.txt -r agent/requirements.txt -e "server/api[test]"
cd server\console; npm install; cd ..\..
```
**חשוב:** `contracts` חייב להיות ראשון, אחרת ההתקנה נכשלת עם `No matching distribution found for agentguard-contracts`.

## שלב 1: שרת (חלון PowerShell 1)
```powershell
cd server\api
..\..\.venv\Scripts\python -m uvicorn app.main:app --reload
```
בדיקה: http://127.0.0.1:8000/healthz צריך להחזיר `{"status":"ok"}`.

## שלב 2: קונסולת הניהול (חלון 2)
```powershell
cd server\console
npm run dev
```
נכנסים ל-http://localhost:5173 עם:
- משתמש: `admin`
- סיסמה: `admin-dev-password`
- קוד 6 ספרות: מאפליקציית authenticator. מוסיפים אליה ידנית את הסוד `JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP`.

## שלב 3: חיבור הסוכן לשרת (פעם אחת)
1. בקונסולה, בעמוד **Employees**, מוסיפים מזהה עובד, למשל `E-17`.
2. בעמוד **Codes** יוצרים קוד הרשמה ומעתיקים אותו. הקוד מוצג פעם אחת.
3. בחלון 3, מריצים:
```powershell
.venv\Scripts\python -m agent enroll --server http://127.0.0.1:8000 --code <הקוד> --employee E-17
```
צריך לראות `Enrolled.`

## שלב 4: הסוכן (חלון 3, נשאר פתוח)
```powershell
.venv\Scripts\python -m agent
```
בלוג צריך לראות `desktop capture: running`. מופיע גם סמל ירוק ב-tray. להפסקה: tray ואז "יציאה". מריצים מופע אחד בלבד.

## שלב 5: התוסף בדפדפן
1. רושמים את הסוכן כ-host של התוסף:
```powershell
.venv\Scripts\python -m agent register --extension-id ddkadcfaffefijndpiicnpejjahjnkik --dev
```
   הפקודה מוסיפה גם הפעלה אוטומטית בכניסה ל-Windows. אם לא רוצים אותה, מוחקים את הערך `AgentGuard` ב-`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`.
2. ב-Chrome נכנסים ל-`chrome://extensions` ומפעילים **Developer mode**.
3. לוחצים **Load unpacked** ובוחרים את התיקייה `extension`.
4. בודקים שה-ID הוא `ddkadcfaffefijndpiicnpejjahjnkik`.

## שלב 6: בדיקה
בדף claude.ai (אחרי רענון) מקלידים `הת.ז שלי 123456782` ושולחים. אמור להיפתח חלון אישור, ואחרי אישור ההודעה נשלחת עם `ID_001` במקום המספר.
האירוע מופיע בקונסולה בעמוד **Events**.

## אם משהו לא עובד
| בעיה | מה לבדוק |
|---|---|
| `No matching distribution found for agentguard-contracts` | להתקין `contracts` לפני כל השאר |
| התוסף לא מתחבר | ה-ID חייב להיות `ddkadcfaffefijndpiicnpejjahjnkik`, והסוכן חייב לרוץ |
| `Enrollment failed` | הקוד כבר נוצל או פג, או שה-ID של העובד לא נוסף בקונסולה |
| הסוכן עובד אבל בלי policy מהשרת | להבטיח שהשרת רץ ושעשיתם שלב 3 |

## הערות
- לצורך בדיקות אפשר להריץ את הסוכן עם `--mock`, שמזהה רק ת"ז תקנית וכמה שמות.
- הסיסמה והסוד הם ברירות מחדל לפיתוח בלבד. בייצור השרת מסרב לעלות איתם.
