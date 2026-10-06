/**
 * MovieApp 自定义组件库 - StatusBar
 * iOS 风格状态栏组件，包含时间、信号、WiFi、电池图标
 * 从 MovieApp 设计稿中提取的通用组件模式
 */

export interface StatusBarOptions {
  /** 时间文本，默认 "9:41" */
  time?: string;
  /** 文字颜色，默认 "#FFFFFF" */
  fontColor?: ResourceColor;
  /** 信号强度 1-4，默认 4 */
  signalStrength?: number;
  /** 电池电量百分比 0-100，默认 100 */
  batteryLevel?: number;
  /** 是否充电，默认 false */
  isCharging?: boolean;
}

@Builder
export function StatusBar(options?: StatusBarOptions) {
  Row() {
    // 时间
    Text(options?.time ?? '9:41')
      .fontSize(15)
      .fontWeight(FontWeight.Medium)
      .fontColor(options?.fontColor ?? '#FFFFFF')
    Blank()
    // 右侧状态图标
    Row() {
      // 信号
      Row() {
        ForEach([1, 2, 3, 4], (item: number) => {
          Column()
            .width(3)
            .height(4 + (item - 1) * 2)
            .backgroundColor(options?.fontColor ?? '#FFFFFF')
            .margin({ left: 2 })
        }, (item: number) => item.toString())
      }.alignItems(VerticalAlign.Bottom).height(10)
      // WiFi
      Text('')
        .fontSize(14)
        .fontColor(options?.fontColor ?? '#FFFFFF')
        .margin({ left: 8 })
      // 电池
      Row() {
        Row()
          .width(20)
          .height(10)
          .border({ width: 1, color: options?.fontColor ?? '#FFFFFF' })
          .borderRadius(2)
        Column()
          .width(2)
          .height(4)
          .backgroundColor(options?.fontColor ?? '#FFFFFF')
          .margin({ left: 1 })
      }.alignItems(VerticalAlign.Center)
    }
  }
  .width('100%')
  .height(44)
  .padding({ left: 21, right: 21 })
  .alignItems(VerticalAlign.Center)
}