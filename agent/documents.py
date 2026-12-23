"""Coordinate document work without exposing internal role names to the user."""
from pathlib import Path
from threading import Lock, Thread


def verify(path):
    if path.suffix == ".docx":
        from docx import Document
        doc = Document(path)
        if not any(p.text.strip() for p in doc.paragraphs):
            raise ValueError("Word vacío")
    else:
        from pptx import Presentation
        if len(Presentation(path).slides) < 3:
            raise ValueError("Presentación sin contenido")


def run_project(request, writer, designers, report):
    outputs = []
    draft = ""
    formats = ("word", "ppt") if request["type"] == "both" else (request["type"],)
    for fmt in formats:
        try:
            report(f"Redactando {fmt.upper()}")
            content = writer(request, fmt, draft)
            if fmt == "word":
                draft = content
            report(f"Diseñando {fmt.upper()}")
            path = Path(designers[fmt](content, request["title"], request["palette"]))
            report(f"Verificando {path.name}")
            verify(path)
            outputs.append(f"Listo: {path}")
        except Exception as error:
            outputs.append(f"Error en {fmt.upper()}: {str(error)[:200]}")
        report(outputs[-1])
    return "\n".join(outputs)


class DocumentJobs:
    def __init__(self):
        self.lock = Lock()
        self.running = False
        self.status = "Sin proyectos de documentos en esta sesión."

    def start(self, request, create, ui):
        with self.lock:
            if self.running:
                return "Ya hay un proyecto en curso. " + self.status
            self.running = True
            self.status = "Preparando documentos"

        def report(message):
            self.status = message
            ui.write_log("[Documentos] " + message)

        def work():
            try:
                self.status = create(request, player=ui, report=report)
            except Exception as error:
                report(f"Error al crear documentos: {str(error)[:200]}")
            finally:
                with self.lock:
                    self.running = False

        Thread(target=work, daemon=True).start()
        return "Proyecto iniciado en segundo plano. Consulta document_status para ver el progreso."
