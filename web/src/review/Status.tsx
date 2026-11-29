import { CircleCheck, CircleDashed, CircleHelp } from "lucide-react";
import type { Status } from "../types";

const LOOK: Record<Status, { text: string; className: string; Icon: typeof CircleCheck }> = {
  demonstrated: { text: "Demonstrated", className: "text-good", Icon: CircleCheck },
  needs_verification: { text: "Needs verification", className: "text-warn", Icon: CircleHelp },
  not_assessed: { text: "Not assessed", className: "text-off", Icon: CircleDashed },
};

export const STATUSES = Object.keys(LOOK) as Status[];
export const statusText = (status: Status) => LOOK[status].text;

export default function StatusPill({ status }: { status: Status }) {
  const { text, className, Icon } = LOOK[status];
  return (
    <span className={`inline-flex items-center gap-1.5 text-xs font-medium ${className}`}>
      <Icon size={14} /> {text}
    </span>
  );
}
