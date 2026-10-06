/**
 * MovieApp 自定义组件库 - BottomNavTab
 * 底部导航标签项，含图标和角标
 * 从 Movie Detail Screen 设计稿提取
 */

export interface BottomNavTabOptions {
  /** 图标（使用文本 emoji 或 Unicode 字符） */
  icon: string;
  /** 标签文本 */
  label?: string;
  /** 角标数字 */
  badge?: number;
  /** 是否选中 */
  selected?: boolean;
  /** 选中颜色，默认 "#C70C3C" */
  activeColor?: ResourceColor;
  /** 未选中颜色，默认 "#999999" */
  inactiveColor?: ResourceColor;
  /** 点击回调 */
  onClick?: () => void;
}

@Builder
export function BottomNavTab(options: BottomNavTabOptions) {
  Column() {
    Badge({
      count: options.badge,
      position: BadgePosition.RightTop,
      style: { fontSize: 10, color: '#FFFFFF' }
    }) {
      Text(options.icon)
        .fontSize(22)
        .fontColor(options.selected ? (options.activeColor ?? '#C70C3C') : (options.inactiveColor ?? '#999999'))
    }

    if (options.label) {
      Text(options.label)
        .fontSize(10)
        .fontColor(options.selected ? (options.activeColor ?? '#C70C3C') : (options.inactiveColor ?? '#999999'))
        .margin({ top: 4 })
    }
  }
  .alignItems(HorizontalAlign.Center)
  .onClick(options.onClick)
}

/**
 * MovieApp 自定义组件库 - BottomNavBar
 * 底部导航栏，由多个 BottomNavTab 组成
 */
export interface BottomNavBarOptions {
  /** 标签项列表 */
  tabs: Array<{
    icon: string;
    label?: string;
    badge?: number;
  }>;
  /** 选中索引 */
  selectedIndex?: number;
  /** 选中颜色 */
  activeColor?: ResourceColor;
  /** 未选中颜色 */
  inactiveColor?: ResourceColor;
  /** 切换回调 */
  onSelect?: (index: number) => void;
}

@Builder
export function BottomNavBar(options: BottomNavBarOptions) {
  Row() {
    ForEach(options.tabs, (tab: { icon: string; label?: string; badge?: number }, index: number) => {
      BottomNavTab({
        icon: tab.icon,
        label: tab.label,
        badge: tab.badge,
        selected: index === (options.selectedIndex ?? 0),
        activeColor: options.activeColor,
        inactiveColor: options.inactiveColor,
        onClick: () => { options.onSelect?.(index); }
      })
      .layoutWeight(1)
    }, (tab: { icon: string }, index: number) => tab.icon + index.toString())
  }
  .width('100%')
  .height(80)
  .padding({ left: 24, right: 24, top: 8, bottom: 8 })
  .backgroundColor('#FFFFFF')
}