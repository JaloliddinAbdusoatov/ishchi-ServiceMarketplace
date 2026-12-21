import { forwardRef, useState, type ComponentProps } from "react";
import {
  EyeIcon as Eye,
  EyeSlashIcon as EyeOff,
} from "@/components/ui/icons";
import { useTranslation } from "react-i18next";
import { Input } from "@/components/ui/input";

export const PasswordInput = forwardRef<HTMLInputElement, ComponentProps<typeof Input>>((props, ref) => {
  const { t } = useTranslation();
  const [visible, setVisible] = useState(false);
  return <div className="relative">
    <Input {...props} ref={ref} type={visible ? "text" : "password"} className="pr-12" />
    <button type="button" aria-controls={props.id} aria-label={t(visible ? "common.hidePassword" : "common.showPassword")}
      className="absolute inset-y-0 right-0 grid w-11 place-items-center rounded-lg text-muted-foreground hover:text-primary"
      onClick={() => setVisible(!visible)}>
      {visible ? <EyeOff size={18} /> : <Eye size={18} />}
    </button>
  </div>;
});
PasswordInput.displayName = "PasswordInput";
