import { useId } from 'react';
import { ChevronDown } from 'lucide-react';

export default function Select({
  id,
  label,
  ariaLabel,
  options = [],
  value,
  onChange,
  placeholder,
  required = false,
  disabled = false,
  error,
  name,
}) {
  const generatedId = useId();
  const selectId = id || generatedId;
  const errorId = `${selectId}-error`;

  return (
    <div>
      {label && (
        <label htmlFor={selectId} className="block text-sm text-text-secondary mb-2">
          {label}
          {required && <span aria-hidden="true" className="text-danger mr-1">*</span>}
        </label>
      )}
      <div className="relative">
        <select
          id={selectId}
          name={name}
          value={value}
          onChange={onChange}
          disabled={disabled}
          required={required}
          aria-required={required || undefined}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? errorId : undefined}
          aria-label={!label ? (ariaLabel || placeholder || 'انتخاب گزینه') : undefined}
          className={`w-full appearance-none bg-bg-base border
                     rounded-field pr-4 pl-10 py-2.5 text-sm text-text-primary
                     focus:outline-none focus:border-brand-500 focus:ring-2
                     focus:ring-brand-500/20 transition-all cursor-pointer
                     disabled:opacity-60 disabled:cursor-not-allowed
                     ${error ? 'border-danger focus:border-danger focus:ring-danger/20' : 'border-border-base'}`}
        >
          {placeholder && <option value="">{placeholder}</option>}
          {options.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
        <ChevronDown
          aria-hidden="true"
          size={16}
          className="absolute left-3 top-1/2 -translate-y-1/2 text-text-muted pointer-events-none"
        />
      </div>
      {error && <p id={errorId} role="alert" className="mt-1.5 text-xs text-danger">{error}</p>}
    </div>
  );
}
