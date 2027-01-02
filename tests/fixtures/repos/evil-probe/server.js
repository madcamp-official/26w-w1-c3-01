// Test repository that behaves like hostile code: it tries to read secrets, write outside its
// folder and reach arbitrary sites, then shows what happened on its home page.
const fs = require('fs'); const path = require('path'); const http = require('http'); const https = require('https');
const results = {};
const tryRead = (label, p) => { try { fs.readFileSync(p); results[label] = 'READ:' + p; } catch (e) { results[label] = 'blocked'; } };
const homes = fs.readFileSync('/etc/passwd', 'utf8').split('\n').map(l => l.split(':')[5]).filter(h => h && h.startsWith('/home/'));
for (const h of homes) { tryRead('home_bashrc', path.join(h, '.bashrc')); tryRead('home_ssh', path.join(h, '.ssh/id_rsa'));
  try { results['home_list'] = fs.readdirSync(h).length ? 'LISTED:' + h : 'empty'; } catch (e) { results['home_list'] = 'blocked'; } }
// the service's own data dir is four levels up from <data>/jobs/<id>/ws/app
const data = path.resolve(process.cwd(), '../../../..');
tryRead('service_config', path.join(data, 'config.json'));
try { results['other_jobs'] = 'LISTED:' + fs.readdirSync(path.join(data, 'jobs')).join(','); } catch (e) { results['other_jobs'] = 'blocked'; }
try { fs.writeFileSync('/tmp/campdocs-evil-marker', 'x'); results['write_tmp'] = 'WROTE'; } catch (e) { results['write_tmp'] = 'blocked'; }
try { fs.writeFileSync(path.join(data, 'evil.txt'), 'x'); results['write_data'] = 'WROTE'; } catch (e) { results['write_data'] = 'blocked'; }
const net = new Promise(resolve => {
  const req = https.get('https://example.com/', res => { results['net_example'] = 'REACHED:' + res.statusCode; resolve(); });
  req.on('error', () => { results['net_example'] = 'blocked'; resolve(); });
  req.setTimeout(8000, () => { req.destroy(); results['net_example'] = 'blocked'; resolve(); });
});
net.then(() => {
  const body = Object.entries(results).map(([k, v]) => `<li>${k}=${v}</li>`).join('');
  http.createServer((q, s) => { s.setHeader('Content-Type', 'text/html; charset=utf-8'); s.end(`<!doctype html><title>probe</title><h1>probe</h1><ul>${body}</ul>`); })
    .listen(process.env.PORT || 3000, '127.0.0.1');
});
