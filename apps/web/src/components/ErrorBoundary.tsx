import { Component, type ErrorInfo, type ReactNode, type RefObject } from "react";

interface ErrorBoundaryProps {
  /** 代表目前路由與開啟要求；改變時離開錯誤狀態 */
  resetKey: string;
  /** 焦點原本所在的內容消失時接手焦點的元素，須位於邊界之外 */
  fallbackRef: RefObject<HTMLElement | null>;
  children: ReactNode;
}

interface ErrorBoundaryState {
  resetKey: string;
  failed: boolean;
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { resetKey: this.props.resetKey, failed: false };

  static getDerivedStateFromError(): Partial<ErrorBoundaryState> {
    return { failed: true };
  }

  // 不用 React 的 key 重設：那會讓正常切換路由時也重新掛載頁面，遺失篩選條件等狀態。
  // 在 render 前比對，切換路由的同一次更新若又拋出例外，仍會停在錯誤畫面
  static getDerivedStateFromProps(
    { resetKey }: ErrorBoundaryProps,
    state: ErrorBoundaryState,
  ): Partial<ErrorBoundaryState> | null {
    return resetKey === state.resetKey ? null : { resetKey, failed: false };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    // 畫面不顯示錯誤細節，除錯資訊只留在主控台
    console.error("頁面顯示時發生錯誤", error, info.componentStack);
    // 焦點隨出錯的內容消失才接手；在頁首或通知上時不搶走
    if (document.activeElement === document.body) {
      this.props.fallbackRef.current?.focus();
    }
  }

  private retry = (): void => {
    // 按鈕隨即消失，先移走焦點才不會落到 body
    this.props.fallbackRef.current?.focus();
    this.setState({ failed: false });
  };

  render(): ReactNode {
    if (!this.state.failed) {
      return this.props.children;
    }
    return (
      <div role="alert" className="space-y-3">
        <p>此頁面發生錯誤，無法顯示。可以重試，或改看其他頁面。</p>
        <button type="button" className="btn" onClick={this.retry}>
          重試
        </button>
      </div>
    );
  }
}
