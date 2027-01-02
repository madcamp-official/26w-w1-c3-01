import { Link } from 'react-router-dom';
export default function Nav() { return <nav style={{display:'flex',gap:12,padding:12,background:'#eef'}}><Link to="/">홈</Link><Link to="/posts">게시글</Link><Link to="/login">로그인</Link></nav>; }
