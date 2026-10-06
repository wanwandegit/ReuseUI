/**
 * MovieApp 自定义组件库 - SearchBar
 * 搜索栏组件，含放大镜图标和输入框
 * 从 Search Result Page / Favourite Screen 设计稿提取
 */

export interface SearchBarOptions {
  /** 占位文本 */
  placeholder?: string;
  /** 搜索框宽度，默认 327 */
  width?: number;
  /** 搜索框高度，默认 40 */
  height?: number;
  /** 背景色，默认 "#F5F6F7" */
  backgroundColor?: ResourceColor;
  /** 搜索值 */
  value?: string;
  /** 搜索回调 */
  onSearch?: (value: string) => void;
  /** 输入变化回调 */
  onChange?: (value: string) => void;
}

@Builder
export function SearchBar(options?: SearchBarOptions) {
  Row() {
    Text('🔍')
      .fontSize(16)
      .margin({ left: 12, right: 8 })

    TextInput({ placeholder: options?.placeholder ?? 'Search...', text: options?.value })
      .fontSize(14)
      .fontColor('#333333')
      .backgroundColor(Color.Transparent)
      .layoutWeight(1)
      .onChange(options?.onChange)
      .onSubmit(options?.onSearch)
  }
  .width(options?.width ?? 327)
  .height(options?.height ?? 40)
  .backgroundColor(options?.backgroundColor ?? '#F5F6F7')
  .borderRadius(20)
  .alignItems(VerticalAlign.Center)
}