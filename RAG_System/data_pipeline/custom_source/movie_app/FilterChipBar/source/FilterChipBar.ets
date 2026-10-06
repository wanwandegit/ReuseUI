/**
 * MovieApp 自定义组件库 - FilterChipBar
 * 横向分类筛选标签栏
 * 从 Search Result Page / Favourite Screen 设计稿提取
 */

export interface FilterChip {
  /** 标签文本，如 "All"、"Horror"、"Action" */
  label: string;
  /** 是否选中 */
  selected?: boolean;
}

export interface FilterChipBarOptions {
  /** 筛选标签列表 */
  chips: FilterChip[];
  /** 选中标签索引 */
  selectedIndex?: number;
  /** 选中颜色，默认 "#C70C3C" */
  activeColor?: ResourceColor;
  /** 未选中颜色，默认 "#F5F6F7" */
  inactiveColor?: ResourceColor;
  /** 选中文字颜色，默认 "#FFFFFF" */
  activeTextColor?: ResourceColor;
  /** 未选中文字颜色，默认 "#333333" */
  inactiveTextColor?: ResourceColor;
  /** 标签切换回调 */
  onSelect?: (index: number) => void;
}

@Builder
export function FilterChipBar(options: FilterChipBarOptions) {
  Scroll() {
    Row() {
      ForEach(options.chips, (chip: FilterChip, index: number) => {
        Text(chip.label)
          .fontSize(13)
          .fontWeight(chip.selected ?? (index === (options.selectedIndex ?? 0)) ? FontWeight.Medium : FontWeight.Normal)
          .fontColor(chip.selected ?? (index === (options.selectedIndex ?? 0)) ? (options.activeTextColor ?? '#FFFFFF') : (options.inactiveTextColor ?? '#333333'))
          .padding({ left: 16, right: 16, top: 8, bottom: 8 })
          .backgroundColor(chip.selected ?? (index === (options.selectedIndex ?? 0)) ? (options.activeColor ?? '#C70C3C') : (options.inactiveColor ?? '#F5F6F7'))
          .borderRadius(16)
          .margin({ right: 8 })
          .onClick(() => {
            options.onSelect?.(index)
          })
      }, (chip: FilterChip, index: number) => chip.label + index.toString())
    }
    .padding({ left: 24, right: 24 })
  }
  .scrollable(ScrollDirection.Horizontal)
  .scrollBar(BarState.Off)
  .width('100%')
  .height(44)
}