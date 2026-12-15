# החלק של מיכל: PDF, Word, כספת ושחזור

| נתיב | מה יש בו | מצב |
|------|----------|------|
| `mocks/mock_adapters.py` | `MockFileAdapter` ל-pdf/docx. אם יש `fixtures/expected/<קובץ>.json`: מקטע לכל שורה בו. אחרת: מקטעים קבועים (כותרת, טבלה, טקסט לבן, הערה, מטא-דאטה, PDF עם bbox וכיסוי חלקי). `apply` מעתיק את הקובץ כעותק נקי וכותב לידו `.mock.json` | 14.12 ✓ |
| `mocks/mock_vault.py` | `MockVault` = הכספת בזיכרון | 14.12 ✓ |
| `engine/adapters/doccommon/ops.py` | בדיקת EditPlan, החלה על מקטעים, הסרת מוסתר, בדיקת שאריות. משותף לדמה ולמתאמים | ✓ |
| `engine/vault/memory.py` | `InMemoryVault`: טוקן עקבי, נרמול (רווחים, אותיות, גרשיים, ניקוד), הפרדת scope, שחזור עם תחיליות עבריות | 17.12 ✓ |
| `engine/vault/restore_api.py` + `restore_panel/index.html` | החלונית: `window.pywebview.api.restore(text)`; בדפדפן רגיל רצה מול פונקציית דמה | שלד ✓ |
| `engine/adapters/docx/` | מתאם Word אמיתי: גוף, טבלאות (כולל מקוננות), כותרות, הערות, הערות שוליים, תיבות טקסט, metadata, תוכן מוסתר (לבן/זעיר/vanish), שמירת עיצוב, בדיקת שאריות. `python -m engine.adapters.docx extract FILE` | ✓ |
| `engine/adapters/pdf/` | מתאם PDF אמיתי (PyMuPDF): סדר קריאה נכון לעברית (bidi לפי מיקום), מקטע לבלוק, טקסט מוסתר (לבן, זעיר, שקוף, מחוץ לעמוד, מכוסה בריבוע), הערות, סימניות, metadata, תמונה בלי OCR = partial. השחרה אמיתית (`apply_redactions`) + טוקן במקום, בדיקת collateral ושאריות. `python -m engine.adapters.pdf extract FILE` | ✓ |
| `engine/vault/` (SQLite + DPAPI) | כספת מוצפנת | 21.12 |

```
pip install -e contracts
python -m pytest engine/adapters/tests engine/vault/tests tests/contract
python -m mocks.mock_adapters extract fixtures/claim_letter.pdf --file-id f1
```

PyMuPDF ברישיון AGPL: בסדר לפרויקט אקדמי, לבדוק לפני פיילוט אצל לקוח.
