const form = document.querySelector('#upload-form');
const fileInput = document.querySelector('#file');
const dropZone = document.querySelector('#drop-zone');
const fileName = document.querySelector('#file-name');
const fileHint = document.querySelector('#file-hint');
const fileLimit = document.querySelector('#file-limit');
const source = document.querySelector('#source');
const engineNote = document.querySelector('#engine-note');
const checkEngine = document.querySelector('#check-engine');
const uploadButton = document.querySelector('#upload-button');
const formMessage = document.querySelector('#form-message');
const bookList = document.querySelector('#book-list');
const bookCount = document.querySelector('#book-count');
const emptyLibrary = document.querySelector('#empty-library');
const libraryMessage = document.querySelector('#library-message');
const libraryAnnouncement = document.querySelector('#library-announcement');
const libraryFeedback = document.querySelector('#library-feedback');
const clearButton = document.querySelector('#clear-library');
const clearDialog = document.querySelector('#clear-dialog');
const cancelClear = document.querySelector('#cancel-clear');
const confirmClear = document.querySelector('#confirm-clear');

const languageNames = new Intl.DisplayNames(['pt-BR'], {type: 'language'});
const dates = new Intl.DateTimeFormat('pt-BR', {dateStyle: 'medium'});
const statusLabels = {
  queued: 'Na fila', processing: 'Traduzindo', ready: 'Pronto para leitura', failed: 'Falha no processamento',
  deleting: 'Exclusão pendente',
};
let selectedFile = null;
let uploadLimit = 50;
let uploading = false;
let clearing = false;
let previousBooks = [];
let renderedBooks = null;
let libraryRequest = 0;
let pollTimer;

async function request(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Não foi possível concluir a operação.');
  return data;
}

function setMessage(text = '', error = false) {
  formMessage.textContent = text;
  formMessage.hidden = !text;
  formMessage.classList.toggle('error', error);
}

function updateUploadControls() {
  const busy = uploading || clearing;
  uploadButton.disabled = busy || !selectedFile;
  uploadButton.textContent = uploading ? 'Enviando PDF…' : 'Traduzir para português';
  source.disabled = fileInput.disabled = clearButton.disabled = busy;
}

function selectFile(file) {
  selectedFile = null;
  let validation = '';
  if (file) {
    if (!/\.pdf$/i.test(file.name) && file.type !== 'application/pdf') {
      validation = 'Selecione um arquivo no formato PDF.';
    } else if (file.size === 0) {
      validation = 'O arquivo selecionado está vazio.';
    } else if (file.size > uploadLimit * 1024 * 1024) {
      validation = `O PDF ultrapassa o limite de ${uploadLimit} MB.`;
    } else {
      selectedFile = file;
    }
  }
  if (!selectedFile) fileInput.value = '';
  fileName.textContent = selectedFile ? selectedFile.name : 'Escolher um PDF';
  fileHint.textContent = selectedFile ? 'Clique para trocar o arquivo' : 'ou arraste o arquivo para cá';
  setMessage(validation, Boolean(validation));
  updateUploadControls();
}

fileInput.addEventListener('change', () => selectFile(fileInput.files[0]));
dropZone.addEventListener('dragover', (event) => {
  if (!event.dataTransfer.types.includes('Files')) return;
  event.preventDefault();
  if (!uploading && !clearing) dropZone.classList.add('is-dragging');
});
dropZone.addEventListener('dragleave', (event) => {
  if (!dropZone.contains(event.relatedTarget)) dropZone.classList.remove('is-dragging');
});
dropZone.addEventListener('drop', (event) => {
  event.preventDefault();
  dropZone.classList.remove('is-dragging');
  if (uploading || clearing) return;
  if (event.dataTransfer.files.length !== 1) {
    setMessage('Envie um livro por vez.', true);
    return;
  }
  fileInput.value = '';
  selectFile(event.dataTransfer.files[0]);
});

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!selectedFile || uploading || clearing) return;
  const parameters = new URLSearchParams({name: selectedFile.name, source: source.value});
  uploading = true;
  updateUploadControls();
  setMessage('');
  showLibraryFeedback('');
  try {
    await request(`/api/books?${parameters}`, {
      method: 'POST', headers: {'Content-Type': 'application/pdf'}, body: selectedFile,
    });
    selectFile(null);
    setMessage('PDF recebido. Acompanhe o progresso na biblioteca.');
    await refreshLibrary();
  } catch (error) {
    setMessage(error.message, true);
  } finally {
    uploading = false;
    updateUploadControls();
  }
});

function languageName(code) {
  try {
    return languageNames.of(code) || code;
  } catch {
    return code;
  }
}

async function refreshEngine() {
  checkEngine.disabled = true;
  try {
    const engine = await request('/api/engine');
    uploadLimit = engine.max_upload_mb;
    fileLimit.textContent = `Arquivo PDF · até ${uploadLimit} MB`;
    if (selectedFile && selectedFile.size > uploadLimit * 1024 * 1024) selectFile(selectedFile);
    const selection = source.value;
    const languages = engine.languages.sort((a, b) => languageName(a).localeCompare(languageName(b), 'pt-BR'));
    source.replaceChildren(new Option('Detectar automaticamente', 'auto'),
      ...languages.map((code) => new Option(languageName(code), code)));
    if (languages.includes(selection)) source.value = selection;
    engineNote.hidden = engine.online;
  } catch {
    engineNote.hidden = false;
  } finally {
    checkEngine.disabled = false;
  }
}

checkEngine.addEventListener('click', refreshEngine);

function showLibraryFeedback(text, error = false) {
  libraryFeedback.textContent = text;
  libraryFeedback.hidden = !text;
  libraryFeedback.classList.toggle('error', error);
}

clearButton.addEventListener('click', () => clearDialog.showModal());
cancelClear.addEventListener('click', () => clearDialog.close());
confirmClear.addEventListener('click', async () => {
  clearDialog.close();
  clearing = true;
  updateUploadControls();
  showLibraryFeedback('Apagando a biblioteca…');
  try {
    await request('/api/books', {method: 'DELETE'});
    setMessage();
    showLibraryFeedback('Biblioteca apagada.');
  } catch (error) {
    showLibraryFeedback(error.message, true);
  } finally {
    await refreshLibrary();
    clearing = false;
    updateUploadControls();
  }
});

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

function bookRow(book) {
  const row = node('li', 'book-item');
  const icon = node('span', 'book-icon');
  icon.setAttribute('aria-hidden', 'true');
  const details = node('div', 'book-details');
  const title = node('h3', 'book-title', book.title);
  const meta = [dates.format(new Date(book.created_at))];
  if (book.pages_total) meta.push(`${book.pages_total} ${book.pages_total === 1 ? 'página' : 'páginas'}`);
  const code = book.detected_source || book.source;
  if (code !== 'auto') meta.push(languageName(code));
  const status = node('p', 'book-status', statusLabels[book.status]);
  details.append(title, node('p', 'book-meta', meta.join(' · ')), status);
  row.append(icon, details);

  if (book.status === 'processing') {
    const progress = node('progress', 'book-progress');
    progress.setAttribute('aria-label', `Tradução de ${book.title}`);
    if (book.pages_total) {
      progress.max = book.pages_total;
      progress.value = book.pages_done;
      status.textContent = `Traduzindo · ${book.pages_done} de ${book.pages_total} páginas processadas`;
    } else {
      status.textContent = 'Analisando PDF…';
    }
    details.append(progress);
  }

  if (book.status === 'ready' || (book.status === 'failed' && book.retryable)) {
    const actions = node('div', 'book-actions');
    if (book.status === 'ready') {
      const read = node('a', 'action read', 'Ler livro');
      const download = node('a', 'action', 'Baixar HTML');
      read.href = `/livros/${book.id}`;
      read.setAttribute('aria-label', `Ler ${book.title}`);
      download.href = `${read.getAttribute('href')}/baixar`;
      download.setAttribute('aria-label', `Baixar HTML de ${book.title}`);
      actions.append(read, download);
      if (book.pages_empty) {
        const warning = book.pages_empty === 1 ? '1 página sem texto extraído' : `${book.pages_empty} páginas sem texto extraído`;
        status.textContent = `Pronto para leitura · ${warning}`;
      }
    } else {
      const retry = node('button', 'action', 'Tentar novamente');
      retry.type = 'button';
      retry.addEventListener('click', async () => {
        retry.disabled = true;
        try {
          await request(`/api/books/${book.id}/retry`, {method: 'POST'});
          await refreshLibrary();
        } catch (error) {
          status.textContent = error.message;
        } finally {
          retry.disabled = false;
        }
      });
      actions.append(retry);
    }
    row.append(actions);
  }
  if (book.status === 'failed') {
    status.classList.add('error');
    status.textContent = book.error || statusLabels.failed;
  }
  return row;
}

function renderLibrary(books) {
  const snapshot = JSON.stringify(books);
  if (renderedBooks === snapshot) return;
  renderedBooks = snapshot;
  const changed = books.filter((book) => {
    const previous = previousBooks.find((entry) => entry.id === book.id);
    return previous && previous.status !== book.status && ['ready', 'failed'].includes(book.status);
  });
  if (changed.length) {
    libraryAnnouncement.textContent = changed.map((book) => `${book.title}. ${statusLabels[book.status]}.`).join(' ');
  }
  previousBooks = books;
  bookCount.textContent = `${books.length} ${books.length === 1 ? 'livro' : 'livros'}`;
  bookCount.hidden = books.length === 0;
  clearButton.hidden = books.length === 0;
  bookList.hidden = books.length === 0;
  emptyLibrary.hidden = books.length > 0;
  libraryMessage.textContent = 'Nenhum livro por aqui. Envie um PDF para começar.';
  bookList.replaceChildren(...books.map(bookRow));
}

async function refreshLibrary() {
  const current = ++libraryRequest;
  clearTimeout(pollTimer);
  let interval = 10000;
  try {
    const data = await request('/api/books');
    if (current !== libraryRequest) return;
    renderLibrary(data.books);
    if (data.books.some((book) => ['queued', 'processing'].includes(book.status))) interval = 1200;
  } catch {
    if (current === libraryRequest && !renderedBooks) libraryMessage.textContent = 'Não foi possível carregar a biblioteca. Tentando novamente…';
    interval = 3000;
  } finally {
    if (current === libraryRequest) pollTimer = setTimeout(refreshLibrary, interval);
  }
}

window.addEventListener('focus', refreshLibrary);
refreshEngine();
refreshLibrary();
