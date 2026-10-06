/**
 * MovieApp 自定义组件库 - AuthButton
 * 登录/注册/访客按钮组件
 * 从 Sign in or sign up Screen 设计稿提取
 */

export type AuthButtonVariant = 'primary' | 'secondary' | 'ghost' | 'social';

export interface AuthButtonOptions {
  /** 按钮文本 */
  label: string;
  /** 按钮样式变体，默认 'primary' */
  variant?: AuthButtonVariant;
  /** 宽度，默认 316 */
  width?: number;
  /** 高度，默认 55 */
  height?: number;
  /** 背景色，覆写 variant 默认色 */
  backgroundColor?: ResourceColor;
  /** 文字颜色，覆写 variant 默认色 */
  fontColor?: ResourceColor;
  /** 是否圆角，默认 true */
  rounded?: boolean;
  /** 左侧图标 */
  icon?: ResourceStr;
  /** 点击回调 */
  onClick?: () => void;
}

@Builder
export function AuthButton(options: AuthButtonOptions) {
  Row() {
    if (options.icon) {
      Image(options.icon)
        .width(20)
        .height(20)
        .margin({ right: 8 })
    }
    Text(options.label)
      .fontSize(16)
      .fontWeight(FontWeight.Medium)
      .fontColor(options.fontColor ?? _getButtonFontColor(options.variant))
  }
  .width(options.width ?? 316)
  .height(options.height ?? 55)
  .backgroundColor(options.backgroundColor ?? _getButtonBgColor(options.variant))
  .borderRadius(options.rounded ?? true ? 12 : 0)
  .alignItems(VerticalAlign.Center)
  .justifyContent(FlexAlign.Center)
  .onClick(options.onClick)
}

function _getButtonBgColor(variant?: AuthButtonVariant): ResourceColor {
  switch (variant) {
    case 'primary': return '#C70C3C';
    case 'secondary': return '#F5F6F7';
    case 'ghost': return '#FFFFFF';
    case 'social': return '#4267B2';
    default: return '#C70C3C';
  }
}

function _getButtonFontColor(variant?: AuthButtonVariant): ResourceColor {
  switch (variant) {
    case 'primary': return '#FFFFFF';
    case 'secondary': return '#333333';
    case 'ghost': return '#666666';
    case 'social': return '#FFFFFF';
    default: return '#FFFFFF';
  }
}