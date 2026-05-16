type Props = {
  className?: string;
  label?: string;
};

export function TypingDots({ className, label }: Props) {
  return (
    <span
      className={`typing-dots${className ? ` ${className}` : ""}`}
      role="status"
      aria-label={label ?? "Loading"}
    >
      <span className="typing-dot" />
      <span className="typing-dot" />
      <span className="typing-dot" />
    </span>
  );
}
