import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { MoreVertical } from 'lucide-react';

export default function ActionMenu({ items }) {
  const [open, setOpen] = useState(false);
  const [coords, setCoords] = useState({ top: 0, left: 0 });
  const buttonRef = useRef(null);
  const menuRef = useRef(null);

  const updateMenuPosition = useCallback(() => {
    if (!buttonRef.current) return;
    const rect = buttonRef.current.getBoundingClientRect();
    if (rect.bottom < 0 || rect.top > window.innerHeight) {
      setOpen(false);
      return;
    }

    const menuWidth = 176;
    const menuHeight = items.length * 36 + 8;
    let left = rect.left + rect.width / 2 - menuWidth / 2;
    left = Math.max(8, Math.min(left, window.innerWidth - menuWidth - 8));
    let top = rect.bottom + 4;
    if (top + menuHeight > window.innerHeight - 8) {
      top = rect.top - menuHeight - 4;
    }
    setCoords({ top, left });
  }, [items?.length]);

  useEffect(() => {
    if (!open) return;

    const handleClickOutside = (e) => {
      if (
        menuRef.current && !menuRef.current.contains(e.target) &&
        buttonRef.current && !buttonRef.current.contains(e.target)
      ) {
        setOpen(false);
      }
    };

    // Keep the portal anchored while the page scrolls. Closing immediately on
    // every scroll can detach a menu while a real pointer/automation click is
    // bringing its item into view.
    const handleScroll = () => updateMenuPosition();
    const handleResize = () => updateMenuPosition();

    document.addEventListener('mousedown', handleClickOutside);
    window.addEventListener('scroll', handleScroll, true);
    window.addEventListener('resize', handleResize);

    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      window.removeEventListener('scroll', handleScroll, true);
      window.removeEventListener('resize', handleResize);
    };
  }, [open, updateMenuPosition]);

  if (!items?.length) return null;

  const handleToggle = () => {
    if (!open) updateMenuPosition();
    setOpen(!open);
  };

  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        aria-label="نمایش عملیات"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={handleToggle}
        className="p-1.5 rounded-field text-text-muted hover:bg-bg-base hover:text-text-primary transition-colors"
      >
        <MoreVertical size={16} />
      </button>

      {open && createPortal(
        <div
          ref={menuRef}
          role="menu"
          aria-label="عملیات"
          dir="rtl"
          style={{ position: 'fixed', top: coords.top, left: coords.left, zIndex: 99999 }}
          className="w-44 bg-bg-overlay border border-border-base rounded-field shadow-2xl overflow-hidden animate-fadeIn"
        >
          {items.map((item, idx) => {
            const Icon = item.icon;
            return (
              <button
                key={idx}
                type="button"
                role="menuitem"
                aria-label={item.label}
                onClick={() => {
                  setOpen(false);
                  item.onClick?.();
                }}
                className={`w-full flex items-center gap-2 px-3 py-2 text-xs transition-colors ${
                  item.variant === 'danger'
                    ? 'text-danger hover:bg-danger/10'
                    : 'text-text-secondary hover:bg-bg-hover hover:text-text-primary'
                }`}
              >
                {Icon && <Icon size={14} />}
                {item.label}
              </button>
            );
          })}
        </div>,
        document.body
      )}
    </>
  );
}
