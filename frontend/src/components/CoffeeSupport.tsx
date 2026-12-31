import React, { useEffect } from "react";
import { Coffee, X } from "lucide-react";

interface CoffeeSupportProps {
  open: boolean;
  onClose: () => void;
}

const CODES = [
  { src: "/donate/alipay.jpg", label: "支付宝", hint: "打开支付宝扫一扫" },
  { src: "/donate/wechat.jpg", label: "微信", hint: "打开微信扫一扫" },
] as const;

/** 顶栏咖啡杯入口：打开后展示作者的微信与支付宝收款码。 */
export const CoffeeSupport: React.FC<CoffeeSupportProps> = ({ open, onClose }) => {
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 backdrop-blur-sm p-4"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="coffee-support-title"
        className="w-full max-w-[720px] max-h-[90vh] overflow-y-auto rounded-[20px] bg-[var(--aw-bg-elevated)] border border-[var(--aw-border-subtle)] shadow-2xl"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="flex items-center justify-between px-6 py-5 border-b border-[var(--aw-border-subtle)]">
          <div>
            <h2 id="coffee-support-title" className="aw-display text-[19px] font-semibold text-[var(--aw-ink)]">
              请作者喝杯咖啡
            </h2>
            <p className="text-[13px] text-[var(--aw-ink-secondary)] mt-0.5">
              如果这个工具帮到了你，欢迎随意打赏。
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-2 rounded-full text-[var(--aw-ink-secondary)] hover:bg-[var(--aw-bg-alt)] transition"
            aria-label="关闭"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-6 grid grid-cols-1 sm:grid-cols-2 gap-5">
          {CODES.map((code) => (
            <figure key={code.label} className="flex flex-col items-center gap-3">
              <img
                src={code.src}
                alt={`${code.label}收款码`}
                className="w-full max-w-[280px] rounded-[16px] bg-white"
              />
              <figcaption className="text-center">
                <p className="text-[14px] font-medium text-[var(--aw-ink)]">{code.label}</p>
                <p className="text-[12px] text-[var(--aw-ink-secondary)] mt-0.5">{code.hint}</p>
              </figcaption>
            </figure>
          ))}
        </div>
      </div>
    </div>
  );
};

export const CoffeeButton: React.FC<{ onClick: () => void }> = ({ onClick }) => (
  <button
    type="button"
    onClick={onClick}
    title="请作者喝咖啡"
    aria-label="请作者喝咖啡"
    className="text-[var(--aw-ink-secondary)] hover:text-[var(--aw-ink)] transition"
  >
    <Coffee className="w-3.5 h-3.5" />
  </button>
);
