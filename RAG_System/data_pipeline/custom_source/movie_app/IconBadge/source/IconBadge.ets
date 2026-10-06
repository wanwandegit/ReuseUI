/**
 * MovieApp 自定义组件库 - IconBadge
 * 图标角标组件，含圆形背景和计数
 * 从 Movie Detail Screen / Notifications Screen 设计稿提取
 */

export interface IconBadgeOptions {
  /** 图标文本（Unicode/emoji） */
  icon: string;
  /** 角标数字 */
  count?: number;
  /** 图标尺寸，默认 24 */
  iconSize?: number;
  /** 容器尺寸，默认 48 */
  containerSize?: number;
  /** 背景色，默认 "#F5F6F7" */
  backgroundColor?: ResourceColor;
  /** 图标颜色，默认 "#333333" */
  iconColor?: ResourceColor;
  /** 是否圆形，默认 true */
  circular?: boolean;
  /** 点击回调 */
  onClick?: () => void;
}

@Builder
export function IconBadge(options: IconBadgeOptions) {
  Badge({
    count: options.count,
    position: BadgePosition.RightTop,
    style: { fontSize: 10, color: '#FFFFFF' }
  }) {
    Circle()
      .width(options.containerSize ?? 48)
      .height(options.containerSize ?? 48)
      .fill(options.backgroundColor ?? '#F5F6F7')
      .overlay({
        builder: Column() {
          Text(options.icon)
            .fontSize(options.iconSize ?? 24)
            .fontColor(options.iconColor ?? '#333333')
        }
        .alignItems(HorizontalAlign.Center)
        .justifyContent(VerticalAlign.Center)
        .width('100%')
        .height('100%')
      })
      .onClick(options.onClick)
  }
}