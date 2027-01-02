const mongoose = require('mongoose');
const { Schema } = mongoose;
const postSchema = new Schema({
  title: { type: String, required: true },
  body: String,
  price: Number,
  author: { type: Schema.Types.ObjectId, ref: 'User', required: true },
  comments: [{ type: Schema.Types.ObjectId, ref: 'Comment' }],
});
const commentSchema = new Schema({
  text: String,
  writer: { type: mongoose.Schema.Types.ObjectId, ref: 'User' },
});
module.exports = mongoose.model('Post', postSchema);
module.exports.Comment = mongoose.model('Comment', commentSchema);
