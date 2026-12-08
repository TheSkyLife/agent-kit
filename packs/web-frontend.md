# Web 前端规则包（web-frontend）

## 适用范围
Web 页面、组件、前端工程。

## 技术栈
- React（或 Vue）优先，TypeScript 强制。
- 构建用 Vite。
- 样式用 CSS Modules / Tailwind，避免全局污染。

## 组件
- 单一职责，可复用。
- Props 类型完整定义，不 any。
- 受控组件，状态清晰。

## 规范
- 组件命名 PascalCase，文件名与组件名一致。
- 事件处理命名 handleXxx，状态命名 xxx/setXxx。
- 无副作用渲染，副作用进 useEffect（依赖完整）。

## 性能
- 列表用 key，避免无效重渲染。
- 大列表虚拟化。
- 图片懒加载。

## 无障碍与体验
- 语义化标签，可访问性（a11y）达标。
- 交互有 loading / 空态 / 错误态。
