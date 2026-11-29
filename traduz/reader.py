from html import escape
from pathlib import Path


READER_CSS = Path(__file__).with_name("web") / "reader.css"


def write_reader(path, book, pages):
    title = escape(book["title"])
    count = book["pages_total"]
    label = "página" if count == 1 else "páginas"
    temporary = path.with_suffix(".html.tmp")
    with temporary.open("w", encoding="utf-8") as reader:
        reader.write(f"""<!doctype html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title} | Traduz</title>
  <style>{READER_CSS.read_text(encoding="utf-8")}</style>
</head>
<body>
  <a class="skip" href="#livro">Ir para o texto</a>
  <header class="masthead" id="inicio"><span>traduz<span class="accent">.</span></span><span>Leitor de livros</span></header>
  <div class="layout">
    <aside><details><summary>Índice de páginas</summary><nav aria-label="Páginas do livro">
""")
        for number in range(1, count + 1):
            reader.write(f'      <a href="#pagina-{number}">Página {number}</a>\n')
        reader.write(f"""    </nav></details></aside>
    <main id="livro">
      <header class="book-heading"><p>Português · {count} {label}</p><h1>{title}</h1></header>
""")
        for number, content in pages:
            reader.write(f'      <section id="pagina-{number}">\n        <h2>Página {number}</h2>\n')
            for paragraph in content:
                reader.write(f"        <p>{escape(paragraph)}</p>\n")
            if not content:
                reader.write('        <p class="empty-page">Página sem texto extraído.</p>\n')
            reader.write("      </section>\n")
        reader.write("""      <footer><a href="#inicio">Voltar ao início</a></footer>
    </main>
  </div>
</body>
</html>
""")
    temporary.replace(path)
