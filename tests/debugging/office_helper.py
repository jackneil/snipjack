"""Office through its own COM interface, for paste_kinds_probe.py: open a fresh document, read back
what a paste put in it, close it without saving. It runs under a Python that has pywin32 (the
SnipJack venv doesn't), so the probe calls it as a separate process and reads one JSON line back.

usage: python office_helper.py open|read|close word|excel|powerpoint|outlook [NAME]

Nothing here saves, sends or touches any document but the one it opened: `open` names it, and
`read` and `close` act on that name only. Outlook's is a draft with the subject below, discarded on
close (and deleted from Drafts if Outlook autosaved it meanwhile); it is never sent.
"""
import json
import sys

import win32com.client
from win32com.client import GetActiveObject

DRAFT_SUBJECT = "SnipJack test (delete me)"
PROG_IDS = {"word": "Word.Application", "excel": "Excel.Application",
            "powerpoint": "PowerPoint.Application", "outlook": "Outlook.Application"}


def application(kind):
    try:
        return GetActiveObject(PROG_IDS[kind]), False
    except Exception:
        return win32com.client.Dispatch(PROG_IDS[kind]), True


def open_document(kind):
    app, _ = application(kind)
    if kind == "word":
        app.Visible = True
        doc = app.Documents.Add()
        doc.Activate()
        return {"name": doc.Name, "caption": doc.ActiveWindow.Caption}
    if kind == "excel":
        app.Visible = True
        book = app.Workbooks.Add()
        book.Activate()
        book.Worksheets(1).Range("A1").Select()
        return {"name": book.Name, "caption": book.Windows(1).Caption}
    if kind == "powerpoint":
        pres = app.Presentations.Add(WithWindow=True)
        pres.Slides.Add(1, 12)  # ppLayoutBlank
        return {"name": pres.Name, "caption": pres.Windows(1).Caption}
    mail = app.CreateItem(0)  # olMailItem
    mail.Subject = DRAFT_SUBJECT
    mail.Display(False)
    return {"name": DRAFT_SUBJECT, "caption": mail.GetInspector.Caption}


def _paragraphs(document):
    """[(text, picture widths in the paragraph)] for a Word document, top to bottom."""
    out = []
    for paragraph in document.Paragraphs:
        rng = paragraph.Range
        widths = [round(shape.Width) for shape in rng.InlineShapes]
        text = rng.Text.replace("\r", "").replace("\x07", "").replace("/", "").strip()
        if widths or text:
            out.append([text, widths])
    return out


def read_document(kind, name):
    app, _ = application(kind)
    if kind == "word":
        doc = app.Documents(name)
        return {"inline": [round(s.Width) for s in doc.InlineShapes], "floating": doc.Shapes.Count,
                "paragraphs": _paragraphs(doc)}
    if kind == "excel":
        sheet = app.Workbooks(name).Worksheets(1)
        cells = [sheet.Cells(row, 1).Text for row in range(1, 7)]
        pictures = [[round(s.Width), s.TopLeftCell.Address] for s in sheet.Shapes]
        return {"column_a": cells, "pictures": pictures}
    if kind == "powerpoint":
        pres = app.Presentations(name)
        slides = [[round(s.Width) for s in slide.Shapes if s.Type == 13] for slide in pres.Slides]  # msoPicture
        return {"slides": slides}
    inspector = next(i for i in app.Inspectors if i.CurrentItem.Subject == DRAFT_SUBJECT)
    doc = inspector.WordEditor
    return {"inline": [round(s.Width) for s in doc.InlineShapes], "paragraphs": _paragraphs(doc)}


def close_document(kind, name):
    app, _ = application(kind)
    if kind == "word":
        app.Documents(name).Close(0)  # wdDoNotSaveChanges
        if app.Documents.Count == 0:
            app.Quit()
    elif kind == "excel":
        app.Workbooks(name).Close(False)
        if app.Workbooks.Count == 0:
            app.Quit()
    elif kind == "powerpoint":
        pres = app.Presentations(name)
        pres.Saved = True
        pres.Close()
        if app.Presentations.Count == 0:
            app.Quit()
    else:
        for inspector in list(app.Inspectors):
            if inspector.CurrentItem.Subject == DRAFT_SUBJECT:
                inspector.CurrentItem.Close(1)  # olDiscard
        drafts = app.Session.GetDefaultFolder(16)  # olFolderDrafts
        for item in [i for i in drafts.Items if getattr(i, "Subject", "") == DRAFT_SUBJECT]:
            item.Delete()
    return {"closed": name}


def main(argv):
    verb, kind = argv[0], argv[1]
    name = argv[2] if len(argv) > 2 else None
    result = {"open": lambda: open_document(kind), "read": lambda: read_document(kind, name),
              "close": lambda: close_document(kind, name)}[verb]()
    print(json.dumps(result))


if __name__ == "__main__":
    main(sys.argv[1:])
