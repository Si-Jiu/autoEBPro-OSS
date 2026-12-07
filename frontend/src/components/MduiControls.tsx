import { useEffect, useRef, type ReactNode } from "react";

interface MduiTextFieldProps {
  id?: string;
  label?: string;
  placeholder?: string;
  value: string;
  type?: "text" | "number" | "password" | "search";
  variant?: "filled" | "outlined";
  disabled?: boolean;
  clearable?: boolean;
  togglePassword?: boolean;
  autocomplete?: string;
  min?: number;
  max?: number;
  step?: number;
  className?: string;
  onInputValue: (value: string) => void;
  children?: ReactNode;
}

export function MduiTextField({
  id,
  label,
  placeholder,
  value,
  type = "text",
  variant = "outlined",
  disabled = false,
  clearable = false,
  togglePassword = false,
  autocomplete,
  min,
  max,
  step,
  className,
  onInputValue,
  children,
}: MduiTextFieldProps) {
  const ref = useRef<HTMLElement & { value: string }>(null);
  const cbRef = useRef(onInputValue);
  cbRef.current = onInputValue;

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (el.value !== value) {
      el.value = value;
    }
  }, [value]);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const handleInput = () => cbRef.current(String(el.value ?? ""));
    el.addEventListener("input", handleInput);
    el.addEventListener("clear", handleInput);
    return () => {
      el.removeEventListener("input", handleInput);
      el.removeEventListener("clear", handleInput);
    };
  }, []);

  return (
    <mdui-text-field
      ref={ref as never}
      id={id}
      label={label}
      placeholder={placeholder}
      value={value}
      type={type}
      variant={variant}
      disabled={disabled || undefined}
      clearable={clearable || undefined}
      toggle-password={togglePassword || undefined}
      autocomplete={autocomplete}
      min={min}
      max={max}
      step={step}
      className={className}
    >
      {children}
    </mdui-text-field>
  );
}

interface MduiSelectProps {
  label?: string;
  value: string;
  variant?: "filled" | "outlined";
  disabled?: boolean;
  className?: string;
  ariaLabel?: string;
  onChangeValue: (value: string) => void;
  children: ReactNode;
}

export function MduiSelect({
  label,
  value,
  variant = "outlined",
  disabled = false,
  className,
  ariaLabel,
  onChangeValue,
  children,
}: MduiSelectProps) {
  const ref = useRef<HTMLElement & { value: string | string[] }>(null);
  const cbRef = useRef(onChangeValue);
  cbRef.current = onChangeValue;

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (el.value !== value) {
      el.value = value;
    }
  }, [value, children]);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const handleChange = () => {
      const next = Array.isArray(el.value) ? el.value[0] ?? "" : String(el.value ?? "");
      cbRef.current(next);
    };
    el.addEventListener("change", handleChange);
    return () => {
      el.removeEventListener("change", handleChange);
    };
  }, []);

  return (
    <mdui-select
      ref={ref as never}
      label={label}
      value={value}
      variant={variant}
      disabled={disabled || undefined}
      aria-label={ariaLabel}
      className={className}
    >
      {children}
    </mdui-select>
  );
}

interface MduiCheckboxProps {
  checked: boolean;
  disabled?: boolean;
  title?: string;
  onToggle: (checked: boolean) => void;
  children?: ReactNode;
}

export function MduiCheckbox({
  checked,
  disabled = false,
  title,
  onToggle,
  children,
}: MduiCheckboxProps) {
  const ref = useRef<HTMLElement & { checked: boolean }>(null);
  const cbRef = useRef(onToggle);
  cbRef.current = onToggle;

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (el.checked !== checked) {
      el.checked = checked;
    }
  }, [checked]);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const handleChange = () => cbRef.current(Boolean(el.checked));
    el.addEventListener("change", handleChange);
    return () => {
      el.removeEventListener("change", handleChange);
    };
  }, []);

  return (
    <mdui-checkbox
      ref={ref as never}
      checked={checked || undefined}
      disabled={disabled || undefined}
      title={title}
    >
      {children}
    </mdui-checkbox>
  );
}

interface MduiSegmentedGroupProps {
  value: string;
  disabled?: boolean;
  fullWidth?: boolean;
  onChangeValue: (value: string) => void;
  children: ReactNode;
}

export function MduiSegmentedGroup({
  value,
  disabled = false,
  fullWidth = false,
  onChangeValue,
  children,
}: MduiSegmentedGroupProps) {
  const ref = useRef<HTMLElement & { value: string | string[] }>(null);
  const cbRef = useRef(onChangeValue);
  cbRef.current = onChangeValue;

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (el.value !== value) {
      el.value = value;
    }
  }, [value]);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const handleChange = () => {
      const next = Array.isArray(el.value) ? el.value[0] ?? "" : String(el.value ?? "");
      if (next) cbRef.current(next);
    };
    el.addEventListener("change", handleChange);
    return () => {
      el.removeEventListener("change", handleChange);
    };
  }, []);

  return (
    <mdui-segmented-button-group
      ref={ref as never}
      selects="single"
      value={value}
      full-width={fullWidth || undefined}
      disabled={disabled || undefined}
    >
      {children}
    </mdui-segmented-button-group>
  );
}

interface MduiTabsProps {
  value: string;
  variant?: "primary" | "secondary";
  onChangeValue: (value: string) => void;
  children: ReactNode;
}

export function MduiTabs({
  value,
  variant = "secondary",
  onChangeValue,
  children,
}: MduiTabsProps) {
  const ref = useRef<HTMLElement & { value?: string }>(null);
  const cbRef = useRef(onChangeValue);
  cbRef.current = onChangeValue;

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (el.value !== value) {
      el.value = value;
    }
  }, [value, children]);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const handleChange = () => {
      if (el.value) cbRef.current(String(el.value));
    };
    el.addEventListener("change", handleChange);
    return () => {
      el.removeEventListener("change", handleChange);
    };
  }, []);

  return (
    <mdui-tabs ref={ref as never} value={value} variant={variant}>
      {children}
    </mdui-tabs>
  );
}
