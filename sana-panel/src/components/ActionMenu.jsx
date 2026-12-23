import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { LoaderCircle, MoreVertical } from 'lucide-react';

export default function ActionMenu({ items }) {
  const [open, setOpen] = useState(false);
  const [pendingItem, setPendingItem] = useState(null);
  const pendingItemRef = useRef(null);
  const [coords, setCoords] = useState({ top: 0, left: 0 });
  const buttonRef = useRef(null);
  const menuRef = useRef(null);
  const focusLastOnOpenRef = useRef(false);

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
  }, [items]);

  useEffect(() => {
    if (!open) return;

    const menuItems = () => (
      menuRef.current
        ? Array.from(menuRef.current.querySelectorAll('[role="menuitem"]:not(:disabled)'))
        : []
    );

    const focusTarget = focusLastOnOpenRef.current
      ? menuItems().at(-1)
      : menuItems()[0];
    focusTarget?.focus();
    focusLastOnOpenRef.current = false;

    const handleClickOutside = (event) => {
      if (
        menuRef.current && !menuRef.current.contains(event.target) &&
        buttonRef.current && !buttonRef.current.contains(event.target)
      ) {
        setOpen(false);
      }
    };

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

  const openMenu = (focusLast = false) => {
    focusLastOnOpenRef.current = focusLast;
    updateMenuPosition();
    setOpen(true);
  };

  const handleToggle = () => {
    if (open) {
      setOpen(false);
      return;
    }
    openMenu(false);
  };

  const handleTriggerKeyDown = (event) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      if (!open) openMenu(event.key === 'ArrowUp');
    }
  };

  const handleMenuKeyDown = (event) => {
    const enabledItems = Array.from(
      menuRef.current?.querySelectorAll('[role="menuitem"]:not(:disabled)') || [],
    );
    if (!enabledItems.length) return;

    const currentIndex = enabledItems.indexOf(document.activeElement);
    let nextIndex = null;

    if (event.key === 'ArrowDown') {
      nextIndex = currentIndex < 0 ? 0 : (currentIndex + 1) % enabledItems.length;
    } else if (event.key === 'ArrowUp') {
      nextIndex = currentIndex < 0
        ? enabledItems.length - 1
        : (currentIndex - 1 + enabledItems.length) % enabledItems.length;
    } else if (event.key === 'Home') {
      nextIndex = 0;
    } else if (event.key === 'End') {
      nextIndex = enabledItems.length - 1;
    } else if (event.key === 'Escape') {
      event.preventDefault();
      setOpen(false);
      buttonRef.current?.focus();
      return;
    } else if (event.key === 'Tab') {
      const focusable = Array.from(document.querySelectorAll(
        'a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])',
      )).filter((element) => element.getClientRects().length > 0);
      const triggerIndex = focusable.indexOf(buttonRef.current);
      const nextElement = focusable[triggerIndex + (event.shiftKey ? -1 : 1)];
      event.preventDefault();
      setOpen(false);
      nextElement?.focus();
      return;
    }

    if (nextIndex !== null) {
      event.preventDefault();
      enabledItems[nextIndex]?.focus();
    }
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
        onKeyDown={handleTriggerKeyDown}
        className="p-1.5 rounded-field text-text-muted hover:bg-bg-base hover:text-text-primary transition-colors"
      >
        <MoreVertical aria-hidden="true" size={16} />
      </button>

      {open && createPortal(
        <div
          ref={menuRef}
          role="menu"
          aria-label="عملیات"
          dir="rtl"
          onKeyDown={handleMenuKeyDown}
          style={{ position: 'fixed', top: coords.top, left: coords.left, zIndex: 99999 }}
          className="w-44 bg-bg-overlay border border-border-base rounded-field shadow-2xl overflow-hidden animate-fadeIn"
        >
          {items.map((item, idx) => {
            const Icon = item.icon;
            const itemKey = item.key || item.label || idx;
            const isPending = pendingItem === itemKey;
            return (
              <button
                key={item.key || item.label || idx}
                type="button"
                role="menuitem"
                tabIndex={-1}
                disabled={Boolean(item.disabled) || isPending || pendingItem !== null}
                aria-label={item.label}
                aria-busy={isPending || undefined}
                onClick={() => {
                  if (pendingItemRef.current !== null) return;
                  setOpen(false);
                  const result = item.onClick?.();
                  if (result && typeof result.then === 'function') {
                    pendingItemRef.current = itemKey;
                    setPendingItem(itemKey);
                    Promise.resolve(result).then(() => {
                      pendingItemRef.current = null;
                      setPendingItem(null);
                    }, () => {
                      pendingItemRef.current = null;
                      setPendingItem(null);
                    });
                  }
                }}
                className={`w-full flex items-center gap-2 px-3 py-2 text-xs transition-colors
                  disabled:cursor-not-allowed disabled:opacity-50
                  ${item.variant === 'danger'
                    ? 'text-danger hover:bg-danger/10'
                    : 'text-text-secondary hover:bg-bg-hover hover:text-text-primary'
                  }`}
              >
                {isPending ? <LoaderCircle aria-hidden="true" size={14} className="animate-spin" /> : Icon && <Icon aria-hidden="true" size={14} />}
                {isPending ? 'در حال انجام...' : item.label}
              </button>
            );
          })}
        </div>,
        document.body
      )}
    </>
  );
}
