// Встраиваем JS из пакета только в автономные браузерные тесты с setContent.
// CSP проверяется отдельно через HTTP с настоящими заголовками приложения.
const fs = require('node:fs');
const path = require('node:path');
exports.readMiniAppHtml = () => {
  const root = path.join(__dirname, '../src/protogen_delta/miniapp/static');
  return fs.readFileSync(path.join(root, 'index.html'), 'utf8').replace(
    '<link rel="stylesheet" href="/static/delta-face.css">',
    () => `<style>${fs.readFileSync(path.join(root, 'delta-face.css'), 'utf8')}</style>`
  ).replace(
    '<script src="/static/delta-face.js" defer></script>',
    () => `<script>${fs.readFileSync(path.join(root, 'delta-face.js'), 'utf8')}</script>`
  ).replace(
    '<script src="/static/app.js" defer></script>',
    () => `<script>${fs.readFileSync(path.join(root, 'app.js'), 'utf8')}</script>`
  ).replace(
    '<script src="/static/keepsakes.js" defer></script>',
    () => `<script>${fs.readFileSync(path.join(root, 'keepsakes.js'), 'utf8')}</script>`
  ).replace(
    '<script src="/static/companion-activity.js" defer></script>',
    () => `<script>${fs.readFileSync(path.join(root, 'companion-activity.js'), 'utf8')}</script>`
  ).replace(
    '<script src="/static/delta-notes.js" defer></script>',
    () => `<script>${fs.readFileSync(path.join(root, 'delta-notes.js'), 'utf8')}</script>`
  );
};
