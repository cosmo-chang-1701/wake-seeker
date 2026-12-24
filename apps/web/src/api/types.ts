/** 後端統一錯誤格式（docs/SPEC.md §6） */
export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
  };
}
