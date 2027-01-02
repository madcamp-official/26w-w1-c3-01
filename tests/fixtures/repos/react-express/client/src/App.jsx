import { Routes, Route } from 'react-router-dom';
import Home from './pages/Home'; import PostList from './pages/PostList'; import Login from './pages/Login';
export default function App() {
  return (<Routes><Route path="/" element={<Home/>}/><Route path="/posts" element={<PostList/>}/><Route path="/login" element={<Login/>}/></Routes>);
}
