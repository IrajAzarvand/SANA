import { useState, useEffect, useRef, useMemo, useId } from 'react';
import { User as UserIcon, ChevronDown, Check, X } from 'lucide-react';
import { usersAPI } from '../api/services/fleet';
import { fetchAllPages } from '../utils/fetchAllPages';
import { getApiErrorMessage } from '../utils/apiErrorMessage.js';
import { getUserComboBoxEmptyMessage } from '../utils/apiLookupUiState.js';

/**
 * ComboBox انتخاب کاربر
 * - همه‌ی کاربران رو یه بار از سرور می‌گیره
 * - توی Frontend با startsWith فیلتر می‌کنه
 * - با انتخاب، اطلاعات کامل کاربر برمی‌گرده
 */
export default function UserComboBox({
  value = '',
  onChange,
  onSelectUser,
  onClearUser,
  selectedUserId = null,
  accountType = 'organization',
  label = 'نام کاربری',
  placeholder = 'تایپ کنید یا انتخاب کنید...',
  required = false,
  error,
  onUsernameAvailabilityChange,
}) {
  const inputId = useId();
  const labelId = `${inputId}-label`;
  const listboxId = `${inputId}-listbox`;
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const [search, setSearch] = useState(value);
  const [allUsers, setAllUsers] = useState([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState(null);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [availabilityAttempt, setAvailabilityAttempt] = useState(0);
  const [usernameAvailability, setUsernameAvailability] = useState('idle');
  const [checkedUsername, setCheckedUsername] = useState('');
  const containerRef = useRef(null);
  const inputRef = useRef(null);

  // sync search با value وقتی از بیرون عوض می‌شه
  useEffect(() => {
    // The input keeps a local editable draft synchronized with its controlled value.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setSearch(value);
  }, [value]);

  // با تغییر نوع حساب، فهرست قبلی نباید برای نوع جدید استفاده شود.
  useEffect(() => {
    // Suggestions belong to one account type; clear them when the type changes.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setAllUsers([]);
    setLoadError(null);
    setLoading(false);
    setOpen(false);
    setActiveIndex(-1);
  }, [accountType]);

  // دریافت کاربران متناسب با نوع حساب؛ پاسخ درخواست قدیمی نادیده گرفته می‌شود.
  useEffect(() => {
    if (!open) return undefined;
    if (allUsers.length > 0) return undefined;

    let cancelled = false;
    const fetchUsers = async () => {
      setLoading(true);
      setLoadError(null);
      try {
        const list = await fetchAllPages(usersAPI.list, {
          account_type: accountType,
        });
        if (!cancelled) setAllUsers(list);
      } catch (e) {
        console.error('Error fetching users:', e);
        if (!cancelled) {
          setAllUsers([]);
          setLoadError(e);
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };

    fetchUsers();
    return () => { cancelled = true; };
  }, [open, accountType, allUsers.length, loadAttempt]);

  // Check uniqueness globally, independently from the account-type-filtered suggestions.
  useEffect(() => {
    if (selectedUserId) {
      onUsernameAvailabilityChange?.('selected');
      return undefined;
    }

    const username = search.trim();
    if (!username) {
      onUsernameAvailabilityChange?.('idle');
      return undefined;
    }

    let cancelled = false;
    onUsernameAvailabilityChange?.('checking');

    const timer = setTimeout(async () => {
      try {
        const result = await usersAPI.checkUsername(username);
        if (cancelled) return;
        const nextStatus = result.available ? 'available' : 'taken';
        setCheckedUsername(username);
        setUsernameAvailability(nextStatus);
        onUsernameAvailabilityChange?.(nextStatus);
      } catch (e) {
        if (cancelled) return;
        console.error('Error checking username availability:', e);
        setCheckedUsername(username);
        setUsernameAvailability('error');
        onUsernameAvailabilityChange?.('error');
      }
    }, 300);

    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [search, selectedUserId, onUsernameAvailabilityChange, availabilityAttempt]);

  const normalizedUsernameSearch = search.trim();
  const displayUsernameAvailability = selectedUserId
    ? 'selected'
    : !normalizedUsernameSearch
      ? 'idle'
      : checkedUsername === normalizedUsernameSearch
        ? usernameAvailability
        : 'checking';

  const openSuggestions = () => {
    if (allUsers.length === 0) setLoading(true);
    setOpen(true);
  };

  // فیلتر توی Frontend
  const filteredUsers = useMemo(() => {
    if (!search || search.trim().length === 0) {
      return allUsers.slice(0, 20); // ۲۰ تای اول
    }

    const q = search.trim().toLowerCase();

    // اول: startsWith با username
    const startsWith = allUsers.filter((u) =>
      u.username.toLowerCase().startsWith(q)
    );

    // دوم: includes با username (اگه startsWith نبود)
    if (startsWith.length === 0) {
      return allUsers
        .filter((u) => u.username.toLowerCase().includes(q))
        .slice(0, 20);
    }

    return startsWith.slice(0, 20);
  }, [allUsers, search]);

  // بستن با کلیک بیرون
  useEffect(() => {
    if (!open) return;

    const handleClickOutside = (e) => {
      if (containerRef.current && !containerRef.current.contains(e.target)) {
        setOpen(false);
      }
    };

    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, [open]);

  const getOptionId = (user) => `${listboxId}-option-${encodeURIComponent(String(user.id))}`;

  const handleSelect = (user) => {
    setSearch(user.username);
    setActiveIndex(-1);
    onChange(user.username);
    if (onSelectUser) onSelectUser(user);
    setOpen(false);
  };

  const handleClear = () => {
    setActiveIndex(-1);
    setSearch('');
    onChange('');
    if (onClearUser) onClearUser();
    if (inputRef.current) inputRef.current.focus();
  };

  const handleInputChange = (e) => {
    const val = e.target.value;
    setActiveIndex(-1);
    setSearch(val);
    onChange(val);

    if (selectedUserId && onClearUser) {
      onClearUser();
    }

    if (!open) openSuggestions();
  };

  const matchedUser = allUsers.find((u) => u.id === selectedUserId);
  const activeOption = activeIndex >= 0 ? filteredUsers[activeIndex] : null;

  const handleInputKeyDown = (event) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      if (!open) openSuggestions();
      setActiveIndex((index) => filteredUsers.length
        ? Math.min(index < 0 ? 0 : index + 1, filteredUsers.length - 1)
        : -1);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      if (!open) openSuggestions();
      setActiveIndex((index) => filteredUsers.length
        ? (index < 0 ? filteredUsers.length - 1 : Math.max(index - 1, 0))
        : -1);
    } else if (event.key === 'Enter' && open && activeOption) {
      event.preventDefault();
      handleSelect(activeOption);
    } else if (event.key === 'Escape' && open) {
      event.preventDefault();
      setOpen(false);
      setActiveIndex(-1);
    } else if (event.key === 'Tab' && open) {
      setOpen(false);
      setActiveIndex(-1);
    }
  };

  return (
    <div ref={containerRef} className="relative">
      {label && (
        <label id={labelId} htmlFor={inputId} className="block text-sm text-text-secondary mb-2">
          {label}
          {required && <span className="text-danger mr-1">*</span>}
        </label>
      )}

      <div className="relative">
        <div className="absolute right-3 top-1/2 -translate-y-1/2 text-text-muted pointer-events-none z-10">
          <UserIcon size={18} />
        </div>

        <input
          id={inputId}
          ref={inputRef}
          type="text"
          value={search}
          onChange={handleInputChange}
          onFocus={openSuggestions}
          onKeyDown={handleInputKeyDown}
          required={required}
          aria-required={required || undefined}
          aria-invalid={Boolean(error) || undefined}
          aria-describedby={error ? `${inputId}-error` : undefined}
          placeholder={placeholder}
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={open}
          aria-controls={open ? listboxId : undefined}
          aria-activedescendant={activeOption ? getOptionId(activeOption) : undefined}
          aria-labelledby={label ? labelId : undefined}
          aria-label={!label ? 'نام کاربری' : undefined}
          className={`w-full bg-bg-base border rounded-field
                     pr-11 pl-10 py-2.5 text-sm
                     text-text-primary placeholder:text-text-muted
                     focus:outline-none focus:ring-2 transition-all
                     ${error
                       ? 'border-danger focus:border-danger focus:ring-danger/20'
                       : 'border-border-base focus:border-brand-500 focus:ring-brand-500/20'
                     }`}
        />

        <div className="absolute left-3 top-1/2 -translate-y-1/2 flex items-center gap-1">
          {search && (
            <button
              type="button"
              onClick={handleClear}
              aria-label="پاک کردن نام کاربری"
              className="text-text-muted hover:text-text-primary transition-colors"
            >
              <X aria-hidden="true" size={14} />
            </button>
          )}
          <button
            type="button"
            onClick={() => (open ? setOpen(false) : openSuggestions())}
            aria-label={open ? 'بستن پیشنهادهای کاربران' : 'نمایش پیشنهادهای کاربران'}
            aria-expanded={open}
            className="text-text-muted hover:text-text-primary transition-colors"
          >
            <ChevronDown aria-hidden="true" size={16} />
          </button>
        </div>
      </div>

      {displayUsernameAvailability === 'error' && !selectedUserId && (
        <div role="alert" className="mt-1.5 flex flex-wrap items-center justify-between gap-2 text-[11px] text-warning">
          <span>بررسی تکراری نبودن نام کاربری ناموفق بود؛ پیش از ادامه دوباره تلاش کنید.</span>
          <button type="button" onClick={() => setAvailabilityAttempt((attempt) => attempt + 1)} className="font-medium underline underline-offset-2">
            تلاش دوباره
          </button>
        </div>
      )}

      {selectedUserId && matchedUser && (
        <div className="mt-1.5 flex items-center gap-1.5 text-[10px] text-brand-400">
          <Check size={12} />
          <span>کاربر موجود: {matchedUser.full_name || matchedUser.username}</span>
        </div>
      )}

      {open && (
        <div
          id={listboxId}
          role="listbox"
          aria-label={!label ? "پیشنهادهای کاربران" : undefined}
          aria-labelledby={label ? labelId : undefined}
          className="absolute z-[9999] mt-2 bg-bg-elevated border border-border-base rounded-card shadow-2xl max-h-64 overflow-y-auto"
          style={{ top: '100%', right: 0, left: 0 }}
        >
          {loading ? (
            <div role="status" aria-live="polite" className="p-3 text-center text-xs text-text-muted">
              در حال بارگذاری...
            </div>
          ) : loadError ? (
            <div role="alert" className="p-3 text-center text-xs text-warning">
              <p>{getApiErrorMessage(loadError)}</p>
              <button
                type="button"
                onClick={() => setLoadAttempt((attempt) => attempt + 1)}
                className="mt-2 rounded-lg border border-border-base px-3 py-1.5 font-medium text-text-primary hover:bg-bg-hover"
              >
                تلاش دوباره
              </button>
            </div>
          ) : filteredUsers.length === 0 ? (
            <div className="p-3 text-center text-xs text-text-muted">
              {getUserComboBoxEmptyMessage({
                availability: displayUsernameAvailability,
                search,
              })}
            </div>
          ) : (
            <div className="p-1">
              {filteredUsers.map((u) => (
                <button
                  key={u.id}
                  id={getOptionId(u)}
                  type="button"
                  role="option"
                  tabIndex={-1}
                  aria-selected={activeOption ? activeOption.id === u.id : u.id === selectedUserId}
                  data-active={activeOption?.id === u.id ? 'true' : undefined}
                  data-user-combobox-option={u.username}
                  onClick={() => handleSelect(u)}
                  className={`w-full text-right p-2.5 rounded-field transition-colors flex items-center gap-3
                    ${u.id === selectedUserId ? 'bg-brand-500/10' : activeOption?.id === u.id ? 'bg-bg-hover ring-1 ring-brand-500/40' : 'hover:bg-bg-hover'}`}
                >
                  <div className="w-8 h-8 rounded-full bg-brand-900/40 flex items-center justify-center text-brand-400 font-bold text-xs flex-shrink-0">
                    {u.first_name?.[0] || u.username[0]}
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="text-xs font-medium text-text-primary truncate">
                      {u.full_name || u.username}
                    </div>
                    <div className="text-[10px] text-text-muted font-mono truncate">
                      {u.username} {u.mobile ? `— ${u.mobile}` : ''}
                    </div>
                  </div>
                  {u.id === selectedUserId && (
                    <Check size={14} className="text-brand-400 flex-shrink-0" />
                  )}
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {!selectedUserId && displayUsernameAvailability === 'taken' && (
        <p className="text-xs text-danger mt-1.5">
          این نام کاربری قبلاً در سامانه استفاده شده است.
        </p>
      )}
      {!selectedUserId && displayUsernameAvailability === 'checking' && (
        <p className="text-xs text-text-muted mt-1.5">در حال بررسی سراسری نام کاربری...</p>
      )}
      {!selectedUserId && displayUsernameAvailability === 'error' && (
        <p className="text-xs text-warning mt-1.5">
          بررسی نام کاربری انجام نشد؛ اعتبارسنجی نهایی همچنان در سرور انجام می‌شود.
        </p>
      )}
      {error && <p id={`${inputId}-error`} role="alert" className="text-xs text-danger mt-1.5">{error}</p>}
    </div>
  );
}