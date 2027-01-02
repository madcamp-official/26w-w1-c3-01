const router = require('express').Router();
const User = require('../models/User');
router.post('/signup', async (req, res) => {
  const { email, password, nickname } = req.body;
  const user = await User.create({ email, password, nickname });
  res.status(201).json(user);
});
router.post('/login', async (req, res) => {
  const user = await User.findOne({ email: req.body.email });
  if (!user) return res.status(401).json({ error: 'invalid' });
  res.json({ token: 'x' });
});
router.get('/:id', async (req, res) => { res.json(await User.findById(req.params.id)); });
module.exports = router;
