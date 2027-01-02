const express = require('express');
const router = express.Router();
const Post = require('../models/Post');
router.get('/', async (req, res) => { const page = req.query.page; res.json(await Post.find().limit(20)); });
router.post('/', async (req, res) => { const post = await Post.create(req.body); res.status(201).json(post); });
router.route('/:id').get(async (req, res) => res.json(await Post.findById(req.params.id))).delete(async (req, res) => { await Post.deleteOne({ _id: req.params.id }); res.status(204).end(); });
router.post('/:id/comments', async (req, res) => { const { text } = req.body; res.status(201).json({ text }); });
module.exports = router;
