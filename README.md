# Traduz

Envie um livro em PDF, traduza o texto para português e leia o resultado no navegador. A biblioteca mostra o progresso por página, mantém os livros entre reinicializações e permite baixar cada tradução como um arquivo HTML independente para leitura offline.

## Começar

O aplicativo roda localmente em Linux ou macOS. Você precisa de Python 3.11 ou superior, SQLite 3.35 ou superior e dos utilitários do Poppler. A aplicação web usa a biblioteca padrão do Python.

No Ubuntu ou Debian, instale o Poppler e o suporte a ambientes virtuais.

```sh
sudo apt install python3-venv poppler-utils
```

No macOS com Homebrew, use `brew install python poppler`.

Na raiz do projeto, instale e inicie o motor de tradução no primeiro terminal.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-engine.txt
.venv/bin/python scripts/start_engine.py
```

Na primeira execução, o LibreTranslate baixa os modelos de inglês, espanhol e português. O projeto guarda os modelos em `.models/` para execuções seguintes. Aguarde o motor anunciar `http://127.0.0.1:5000`. Inicie o aplicativo em outro terminal na raiz do projeto.

```sh
python3 -m traduz
```

1. Abra [Traduz no navegador](http://127.0.0.1:8080).
2. Escolha ou arraste um PDF. Use a detecção automática ou selecione o idioma de origem.
3. Clique em **Traduzir para português** e acompanhe o trabalho na biblioteca.
4. Clique em **Ler livro** para navegar pelo índice de páginas ou em **Baixar HTML** para guardar uma cópia.

Se o motor ficar indisponível durante a tradução, use **Tentar novamente** após restabelecer a conexão. O processamento retoma das páginas que ainda precisam ser concluídas.

### Como parar o programa

1. No terminal em que você executou `python3 -m traduz`, pressione **Ctrl+C** e espere o prompt voltar.
2. No terminal em que você iniciou `scripts/start_engine.py`, pressione **Ctrl+C** para parar o LibreTranslate.

Se os serviços estiverem em segundo plano ou os terminais originais estiverem fechados, localize os processos pelas portas em uso.

```sh
lsof -nP -iTCP:8080 -iTCP:5000 -sTCP:LISTEN
```

Use as portas que configurou se forem diferentes. Confira os comandos associados aos PIDs com `ps`. No exemplo abaixo, `12345` representa o Traduz e `12346` o LibreTranslate. Substitua os valores pelos PIDs exibidos na sua máquina.

```sh
ps -p 12345,12346 -o pid=,command=
```

Envie `SIGTERM` primeiro ao processo `python3 -m traduz`.

```sh
kill -TERM 12345
```

Quando o Traduz encerrar, envie o sinal ao processo `scripts/start_engine.py`.

```sh
kill -TERM 12346
```

Fechar a aba só encerra a leitura no navegador. O Traduz guarda as páginas concluídas para retomar as traduções ao reabrir.

### Como apagar os livros salvos

Em **Biblioteca**, clique em **Apagar tudo** e confirme. A limpeza apaga os PDFs originais, os HTMLs e os registros de tradução guardados na biblioteca, incluindo os livros na fila ou em andamento. A ação é definitiva. Cópias que você já baixou podem ser apagadas na pasta de downloads que escolheu.

### Porta 5000 ocupada

Se o LibreTranslate já estiver atendendo na porta `5000` com tradução de inglês e espanhol para português, o comando padrão avisa que o motor está disponível. Abra o Traduz se o aplicativo também estiver rodando. Para alterar os modelos de uma instância ativa, encerre o motor no terminal em que ele foi iniciado e execute o comando com as novas opções. [Abrir o Traduz](http://127.0.0.1:8080)

Se a porta estiver ocupada por outro serviço, inicie o LibreTranslate em outra porta.

```sh
.venv/bin/python scripts/start_engine.py --port 5001
```

Em outro terminal, inicie o Traduz apontando para a porta escolhida.

```sh
TRADUZ_ENGINE_URL=http://127.0.0.1:5001 python3 -m traduz
```

## PDFs digitalizados

Para páginas sem texto selecionável, o Traduz tenta reconhecer o texto com Tesseract. No Ubuntu ou Debian, instale o OCR e os modelos dos idiomas que pretende digitalizar.

```sh
sudo apt install tesseract-ocr tesseract-ocr-eng tesseract-ocr-spa tesseract-ocr-por
```

No macOS com Homebrew, use `brew install tesseract tesseract-lang`. O comando `tesseract --list-langs` mostra os modelos instalados. Ao escolher um idioma de origem na interface, o Traduz dá preferência ao modelo correspondente. Na detecção automática, usa os modelos instalados que constam em `TRADUZ_OCR_LANGS`.

Imagens borradas, layouts complexos e páginas com uma mistura de imagens e texto selecionável podem exigir revisão manual. O leitor indica as páginas das quais não conseguiu extrair texto. Arquivos que exigem senha precisam ser desbloqueados antes do envio.

## Configuração

| Variável de ambiente | Padrão | Uso |
| --- | --- | --- |
| `TRADUZ_PORT` | `8080` | Porta HTTP do aplicativo em `127.0.0.1`. |
| `TRADUZ_DATA_DIR` | `output` | Diretório da biblioteca, dos PDFs originais e dos HTMLs. |
| `TRADUZ_MAX_UPLOAD_MB` | `50` | Limite por arquivo em MiB. |
| `TRADUZ_MAX_PAGES` | `1500` | Limite de páginas por PDF. |
| `TRADUZ_ENGINE_URL` | `http://127.0.0.1:5000` | Endereço base do LibreTranslate. |
| `TRADUZ_ENGINE_API_KEY` | Vazio | Chave, quando exigida pelo motor configurado. |
| `TRADUZ_ENGINE_CHAR_LIMIT` | `1800` | Máximo de caracteres por trecho enviado ao motor. As requisições agrupam até quatro trechos. |
| `TRADUZ_OCR_LANGS` | `eng+por+spa+fra+deu+ita` | Modelos de OCR consultados na detecção automática ou quando o modelo do idioma selecionado está ausente. |

As opções de linha de comando estão em `python3 -m traduz --help`. Use `--load-only` e `--update-models` para acrescentar um idioma, como francês, ao reiniciar o LibreTranslate.

```sh
.venv/bin/python scripts/start_engine.py --load-only en,es,fr,pt --update-models
```

O Traduz usa um idioma de origem por livro. Na detecção automática, o motor analisa uma amostra das primeiras páginas com texto. Para livros com uma capa em outro idioma, selecione o idioma do corpo. Se o português for escolhido como origem, o Traduz gera o leitor a partir do texto recuperado.

Na configuração padrão, o original, o HTML e o motor ficam na sua máquina. Se você configurar outro servidor LibreTranslate, os trechos do livro serão enviados a ele. O aplicativo atende apenas no endereço local e usa uma biblioteca única por diretório de saída.

## Arquivos e processamento

| Caminho | Conteúdo |
| --- | --- |
| `traduz/__main__.py` | Servidor web, validação do upload e rotas do leitor. |
| `traduz/pdf.py` | Extração de blocos de texto com Poppler e OCR com Tesseract. |
| `traduz/translation.py` | Cliente LibreTranslate, detecção de idioma e tradução em lotes. |
| `traduz/library.py` | Fila, persistência e retomada por página no SQLite. |
| `traduz/reader.py`, `traduz/web/` | Geração do leitor HTML e interface da biblioteca. |
| `scripts/start_engine.py` | Inicialização do motor local com cache no projeto. |
| `tests/` | Testes automatizados e geração de PDFs de exemplo. |

Cada envio recebe um identificador. A biblioteca guarda o original em `output/<id>/original.pdf` e, ao concluir, grava `output/<id>/livro.html`. O `output/library.sqlite3` registra metadados, progresso e páginas traduzidas. Para fazer backup da biblioteca completa, encerre o aplicativo e copie `output/`. Para levar apenas um livro, copie seu `livro.html` ou use o botão de download.

O leitor organiza o texto em páginas e parágrafos e inclui os estilos no próprio HTML. Use o PDF original para consultar ilustrações e a diagramação. A qualidade da tradução depende do texto extraído e do modelo instalado, especialmente em livros com vocabulário técnico ou texto literário.

## Testes

```sh
python3 -m unittest discover -v
```

A suíte gera os PDFs em diretórios temporários. Os testes de integração sobem um motor de teste e o Traduz em portas locais livres. Eles cobrem upload, identificação do idioma, leitura, download, falhas de extração, retomada, limpeza da biblioteca e proteção do HTML gerado. O teste de OCR roda quando Tesseract e o modelo de inglês estão disponíveis.

Com o motor local em execução, defina `TRADUZ_TEST_ENGINE_URL` para incluir um teste com tradução real.

```sh
TRADUZ_TEST_ENGINE_URL=http://127.0.0.1:5000 python3 -m unittest discover -v
```

Consulte a documentação do motor para configuração avançada. [Instalação do LibreTranslate](https://docs.libretranslate.com/guides/installation/) · [API do LibreTranslate](https://docs.libretranslate.com/guides/api_usage/)
