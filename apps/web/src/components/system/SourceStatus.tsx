import type { ApiData } from "../../api/useApiData";
import { StatusText } from "../StatusText";

interface SourceStatusProps {
  label: string;
  source: ApiData<unknown>;
}

/** 各區塊獨立回報載入與錯誤，單一來源失敗不影響其他區塊 */
export function SourceStatus({ label, source }: SourceStatusProps) {
  return (
    <>
      <StatusText>{source.loading && `${label}載入中…`}</StatusText>
      {source.error !== null && (
        <p role="alert">
          無法載入{label}：{source.error.message}
        </p>
      )}
      {source.error !== null && source.data !== null && <p>以下為上次成功載入的資料</p>}
    </>
  );
}
