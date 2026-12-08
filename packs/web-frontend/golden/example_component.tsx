// 黄金样本：符合 web-frontend 规则的 React 受控组件示例。
import { useState } from "react";

interface GreetingProps {
  initialName: string;
}

export default function Greeting({ initialName }: GreetingProps) {
  const [name, setName] = useState(initialName);
  const [loading, setLoading] = useState(false);

  const handleChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    setName(event.target.value);
  };

  if (loading) return <p aria-live="polite">加载中…</p>;

  return (
    <div>
      <label htmlFor="name">姓名</label>
      <input id="name" value={name} onChange={handleChange} />
      <p>你好，{name}</p>
    </div>
  );
}
