import React from 'react';
import ReactDOM from 'react-dom/client';
import { App } from './App';
import { IndependentApp } from './IndependentApp';
import './styles.css';

const root = ReactDOM.createRoot(document.getElementById('root')!);
// 审查入口仅按路径装配，普通管理页面不加载 DSH 审查模块。
if (location.pathname === '/dsh/review') {
  const ReviewApp = React.lazy(() => import('./dsh/ReviewApp'));
  root.render(<React.StrictMode><React.Suspense fallback={<p>正在加载审查页面…</p>}>
    <ReviewApp />
  </React.Suspense></React.StrictMode>);
} else {
  root.render(<React.StrictMode>{new URLSearchParams(location.search).has('standalone') ? <IndependentApp /> : <App />}</React.StrictMode>);
}
