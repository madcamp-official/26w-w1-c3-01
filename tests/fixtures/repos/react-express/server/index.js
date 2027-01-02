const express = require('express');
const usersRouter = require('./routes/users');
const app = express();
app.use(express.json());
app.use('/api/users', usersRouter);
app.use('/api/posts', require('./routes/posts'));
app.get('/api/health', (req, res) => res.json({ ok: true }));
app.listen(process.env.PORT || 4000);
