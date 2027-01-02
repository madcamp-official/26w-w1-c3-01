// Camp shop: three menus (shop, board, me); shop has a list and a detail page.
const http = require('node:http');
const PAGES = {
  '/': ['캠프 상점 홈', '<a href="/shop">상점</a> <a href="/board">게시판</a> <a href="/me">내 정보</a>'],
  '/shop': ['상점', '<a href="/shop/items">상품 목록</a> <a href="/">홈</a>'],
  '/shop/items': ['상품 목록', '<a href="/shop/items/1">캠프 머그컵</a>'],
  '/shop/items/1': ['상품 상세', '<p>캠프 머그컵 12,000원</p>'],
  '/board': ['게시판', '<p>공지 3건</p>'],
  '/me': ['내 정보', '<p id="who">불러오는 중</p>'],
};
const SCRIPT = `<script>
fetch('/api/profile?api_key=SHOPKEY_9f8e7d6c5b4a', {headers: {Authorization: 'Bearer tok_SHOP_abcdefghij123456'}})
  .then(r => r.json()).then(d => { const e = document.getElementById('who'); if (e) e.textContent = d.email + ' ' + d.phone; });
</script>`;
http.createServer((req, res) => {
  const path = req.url.split('?')[0];
  if (path === '/api/profile') {
    res.setHeader('Content-Type', 'application/json');
    res.setHeader('Set-Cookie', 'sid=COOKIESECRET_77aa; HttpOnly');
    return res.end(JSON.stringify({name: '김캠프', email: 'camper.kim@example.com', phone: '010-9876-5432'}));
  }
  const page = PAGES[path];
  res.setHeader('Content-Type', 'text/html; charset=utf-8');
  if (!page) { res.statusCode = 404; return res.end('<h1>없음</h1>'); }
  res.end(`<!doctype html><html lang="ko"><meta charset="utf-8"><title>${page[0]}</title>` +
          `<body style="background:#eef"><h1>${page[0]}</h1>${page[1]}${SCRIPT}</body></html>`);
}).listen(process.env.PORT || 3000, '0.0.0.0');
