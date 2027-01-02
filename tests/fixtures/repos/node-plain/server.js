// Minimal web app without dependencies: three pages and a JSON API.
const http = require('http');
const page = (title, body) => `<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>${title}</title>
<style>body{font-family:sans-serif;margin:40px;background:#f7f7fb}nav a{margin-right:12px}</style></head>
<body><nav><a href="/">홈</a><a href="/todos">할 일</a><a href="/about">소개</a></nav><h1>${title}</h1>${body}</body></html>`;
const routes = {
  '/': () => page('할 일 관리', '<p>오늘의 할 일을 정리하세요.</p>'),
  '/todos': () => page('할 일 목록', '<ul><li>기획안 쓰기</li><li>발표 준비</li></ul>'),
  '/about': () => page('소개', '<p>몰입캠프 1주차 프로젝트입니다.</p>'),
};
const server = http.createServer((req, res) => {
  if (req.url === '/api/todos' && req.method === 'GET') {
    res.setHeader('Content-Type', 'application/json');
    return res.end(JSON.stringify([{ id: 1, title: '기획안 쓰기' }]));
  }
  const r = routes[req.url];
  res.setHeader('Content-Type', 'text/html; charset=utf-8');
  if (!r) { res.statusCode = 404; return res.end(page('없음', '')); }
  res.end(r());
});
server.listen(process.env.PORT || 3000, '127.0.0.1');
