/**
 * MovieApp 自定义组件库 - SectionHeader
 * 区域标题栏，含标题文本和可选操作按钮
 * 从 Movie Detail Screen / Notifications Screen / Favourite Screen 设计稿提取
 */

export interface SectionHeaderOptions {
  /** 标题文本 */
  title: string;
  /** 操作按钮文本，如 "See all" */
  actionText?: string;
  /** 标题颜色，默认 "#333333" */
  titleColor?: ResourceColor;
  /** 操作颜色，默认 "#C70C3C" */
  actionColor?: ResourceColor;
  /** 标题字号，默认 18 */
  titleSize?: number;
  /** 操作回调 */
  onAction?: () => void;
}

@Builder
export function SectionHeader(options: SectionHeaderOptions) {
  Row() {
    Text(options.title)
      .fontSize(options.titleSize ?? 18)
      .fontWeight(FontWeight.Bold)
      .fontColor(options.titleColor ?? '#333333')

    Blank()

    if (options.actionText) {
      Text(options.actionText)
        .fontSize(13)
        .fontColor(options.actionColor ?? '#C70C3C')
        .onClick(options.onAction)
    }
  }
  .width('100%')
  .padding({ left: 24, right: 24 })
  .alignItems(VerticalAlign.Center)
}

/**
 * MovieApp 自定义组件库 - ContentCardRow
 * 横向内容卡片行，用于展示一组水平滚动的卡片
 * 从 Movie Detail Screen 设计稿提取（Mark Your Calendar 行）
 */
export interface ContentCard {
  /** 标题 */
  title: string;
  /** 图片资源 */
  image?: ResourceStr;
  /** 图标文本（无图片时使用） */
  icon?: string;
  /** 副标题 */
  subtitle?: string;
}

export interface ContentCardRowOptions {
  /** 卡片列表 */
  items: ContentCard[];
  /** 卡片宽度，默认 120 */
  cardWidth?: number;
  /** 卡片高度，默认 160 */
  cardHeight?: number;
  /** 点击回调 */
  onClick?: (index: number) => void;
}

@Builder
export function ContentCardRow(options: ContentCardRowOptions) {
  Scroll() {
    Row() {
      ForEach(options.items, (item: ContentCard, index: number) => {
        Column() {
          if (item.image) {
            Image(item.image)
              .width(options.cardWidth ?? 120)
              .height(options.cardHeight ?? 160)
              .objectFit(ImageFit.Cover)
              .borderRadius(10)
          } else {
            Circle()
              .width(options.cardWidth ?? 120)
              .height(options.cardWidth ?? 120)
              .fill('#F5F6F7')
              .overlay({
                builder: Text(item.icon ?? '📄')
                  .fontSize(32)
              })
          }

          Text(item.title)
            .fontSize(12)
            .fontColor('#333333')
            .margin({ top: 8 })
            .maxLines(2)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .width(options.cardWidth ?? 120)
        }
        .margin({ right: 12 })
        .onClick(() => { options.onClick?.(index); })
        .alignItems(HorizontalAlign.Center)
      }, (item: ContentCard, index: number) => item.title + index.toString())
    }
    .padding({ left: 24, right: 24 })
  }
  .scrollable(ScrollDirection.Horizontal)
  .scrollBar(BarState.Off)
  .width('100%')
}