/**
 * MovieApp 自定义组件库 - NotificationItem
 * 通知列表项，含图标、标题、描述、时间
 * 从 Notifications Screen 设计稿提取
 */

export interface NotificationItemOptions {
  /** 通知图标 */
  icon?: ResourceStr;
  /** 通知标题 */
  title: string;
  /** 通知描述 */
  description: string;
  /** 时间文本 */
  time?: string;
  /** 是否为新通知 */
  isNew?: boolean;
  /** 点击回调 */
  onClick?: () => void;
}

@Builder
export function NotificationItem(options: NotificationItemOptions) {
  Row() {
    // 图标
    if (options.icon) {
      Image(options.icon)
        .width(40)
        .height(40)
        .borderRadius(20)
        .margin({ right: 12 })
    } else {
      Circle()
        .width(40)
        .height(40)
        .fill('#F5F6F7')
        .margin({ right: 12 })
    }

    // 文本内容
    Column() {
      Row() {
        Text(options.title)
          .fontSize(14)
          .fontWeight(options.isNew ? FontWeight.Bold : FontWeight.Normal)
          .fontColor('#333333')
        Blank()
        if (options.time) {
          Text(options.time)
            .fontSize(11)
            .fontColor('#999999')
        }
      }
      .width('100%')

      Text(options.description)
        .fontSize(12)
        .fontColor('#666666')
        .margin({ top: 4 })
        .maxLines(2)
        .textOverflow({ overflow: TextOverflow.Ellipsis })
    }
    .layoutWeight(1)
    .alignItems(HorizontalAlign.Start)
  }
  .width('100%')
  .padding({ left: 24, right: 24, top: 12, bottom: 12 })
  .alignItems(VerticalAlign.Center)
  .onClick(options.onClick)
}