import type { ReactNode } from "react";
import type { Icon } from "@phosphor-icons/react/lib";
import { Label } from "./label";

interface Props {
  label: ReactNode;
  icon: Icon;
  htmlFor: string;
  children: ReactNode;
}

export function FloatingField({ label, icon: Icon, htmlFor, children }: Props) {
  return (
    <div className="floating-field">
      <Icon aria-hidden="true" className="field-icon" />
      {children}
      <Label htmlFor={htmlFor}>{label}</Label>
    </div>
  );
}
