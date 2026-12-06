import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Search, ArrowUp, ArrowDown, CornerDownLeft, X } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { getCommands, normalizeCommandText } from '../utils/commandPalette';

export default function CommandPalette({ open, onClose }) {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef(null);

  const commands = useMemo(() => getCommands(user), [user]);
  const results = useMemo(() => {
    const q = normalizeCommandText(query);
    return q ? commands.filter((item) => normalizeCommandText(`${item.label} ${item.keywords}`).includes(q)) : commands;
  }, [commands, query]);

  useEffect(() => {
    if (!open) return undefined;
    const focusTimer = window.setTimeout(() => inputRef.current?.focus(), 0);
    return () => window.clearTimeout(focusTimer);
  }, [open]);

  const safeActiveIndex = Math.min(activeIndex, Math.max(results.length - 1, 0));

  const select = useCallback((item) => {
    if (!item) return;
    navigate(item.path);
    onClose();
  }, [navigate, onClose]);

  useEffect(() => {
    if (!open) return undefined;
    const onKeyDown = (event) => {
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        setActiveIndex(results.length ? (safeActiveIndex + 1) % results.length : 0);
      } else if (event.key === 'ArrowUp') {
        event.preventDefault();
        setActiveIndex(results.length ? (safeActiveIndex - 1 + results.length) % results.length : 0);
      } else if (event.key === 'Enter') {
        event.preventDefault();
        select(results[safeActiveIndex]);
      } else if (event.key === 'Escape') {
        onClose();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, results, safeActiveIndex, onClose, select]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-[80] flex items-start justify-center overflow-y-auto bg-black/50 px-3 py-3 pt-[12vh]" onMouseDown={onClose}>
      <div role="dialog" aria-modal="true" aria-label="دستیار دسترسی سریع" className="flex max-h-[calc(100dvh-1.5rem)] w-full max-w-xl flex-col overflow-hidden rounded-xl border border-border-base bg-bg-overlay shadow-2xl" onMouseDown={(event) => event.stopPropagation()}>
        <div className="flex items-center gap-3 border-b border-border-base px-4">
          <Search size={18} className="shrink-0 text-text-muted" />
          <input
            ref={inputRef}
            value={query}
            onChange={(event) => { setQuery(event.target.value); setActiveIndex(0); }}
            placeholder="نام بخش یا قابلیت را بنویسید..."
            className="min-w-0 flex-1 bg-transparent py-4 text-sm text-text-primary placeholder:text-text-muted outline-none"
            aria-label="جستجوی بخش‌ها"
          />
          <button type="button" onClick={onClose} className="rounded p-1.5 text-text-muted hover:bg-bg-hover" aria-label="بستن"><X size={16} /></button>
        </div>
        <div className="min-h-0 max-h-[55vh] flex-1 overflow-y-auto p-2">
          {results.length ? results.map((item, index) => (
            <button type="button" key={item.path} onClick={() => select(item)} onMouseEnter={() => setActiveIndex(index)} className={`flex w-full items-center justify-between rounded-lg px-3 py-3 text-right text-sm transition-colors ${safeActiveIndex === index ? 'bg-bg-hover text-text-primary' : 'text-text-secondary hover:bg-bg-hover'}`}>
              <span>{item.label}</span>
              {safeActiveIndex === index && <CornerDownLeft size={15} className="text-text-muted" />}
            </button>
          )) : <div className="px-4 py-8 text-center text-sm text-text-muted">نتیجه‌ای پیدا نشد.</div>}
        </div>
        <div className="flex items-center gap-4 border-t border-border-base px-3 py-2 text-[10px] text-text-muted">
          <span className="flex items-center gap-1"><ArrowUp size={12} /><ArrowDown size={12} /> انتخاب</span>
          <span className="flex items-center gap-1"><CornerDownLeft size={12} /> ورود</span>
          <span>Esc بستن</span>
        </div>
      </div>
    </div>
  );
}
