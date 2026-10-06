/**
 * Copyright 2023 Pie Design Group
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
import { PieColor } from '../../types/PieColor';
import { PieIcon } from '../common/PieIcon';

export enum PieChatMessageBubbleHorizontalAlign {
  LEFT,
  RIGHT
}

export enum PieChatMessageBubbleVerticalAlign {
  TOP,
  BOTTOM
}

@Component
export struct PieChatMessageBubble {
  @Prop horizontalAlign: PieChatMessageBubbleHorizontalAlign = PieChatMessageBubbleHorizontalAlign.LEFT;
  @Prop verticalAlign: PieChatMessageBubbleVerticalAlign = PieChatMessageBubbleVerticalAlign.TOP;
  messageObject: Object = "";
  @Prop radius: number = 8;
  @Prop mPadding: number = 12;
  @Prop extendWidth: boolean = true;
  @Prop sender: string = '';
  @Prop timeStamp: number = -1;
  @Prop maxWidth: string | number = "80%";
  @StorageProp('PIE_BOX_COLOR') mBoxColor: string = PieColor.Box.toHex();
  @StorageProp('PIE_TEXT_COLOR') mTextColor: string = PieColor.Text.toHex();
  @StorageProp('PIE_TEXT_SECONDARY_COLOR') mTextSecondaryColor: string = PieColor.TextSecondary.toHex();
  @StorageProp('PIE_BORDER_COLOR') mBorderColor: string = PieColor.Border.toHex();
  @Prop hasShadow: boolean = true;
  shadowStyle: ShadowStyle | ShadowOptions = {
    radius: 5,
    color: this.mBorderColor
  };
  customBackgroundColor: ResourceColor = this.mBoxColor;
  customTextColor: ResourceColor = this.mTextColor;
  customTextSecondaryColor: ResourceColor = this.mTextSecondaryColor;
  @BuilderParam customMessageBodyBuilder: (messageObj: Object | string) => void = this.defaultMessageBodyBuilder;
  @BuilderParam customMessageSenderBuilder: (messageObj: Object | string) => void = this.defaultMessageSenderBuilder;
  @BuilderParam customMessageDateBuilder: (messageObj: Object | string) => void = this.defaultMessageDateBuilder;
  avatar: ResourceStr;

  @Builder
  defaultMessageDateBuilder() {
    if (this.timeStamp != -1) {
      Text(new Date(this.timeStamp).toLocaleDateString() + " " + new Date(this.timeStamp).toLocaleTimeString())
        .fontColor(this.customTextSecondaryColor)
        .fontSize(8)
        .margin(4)
    }
  }

  @Builder
  defaultMessageSenderBuilder() {
    if (this.sender != '') {
      Text(this.sender)
        .fontColor(this.customTextSecondaryColor)
        .fontSize(8)
        .margin(4)
    }
  }

  @Builder
  defaultMessageBodyBuilder() {
    Column() {
      Row() {
        Text(this.messageObject.toString())
          .constraintSize({
            maxWidth: this.maxWidth
          })
          .fontColor(this.customTextColor)
          .fontSize(12)
      }
      .shadow(this.hasShadow ? this.shadowStyle : { radius: 0 })
      .borderRadius(this.radius)
      .padding(this.mPadding)
      .backgroundColor(this.customBackgroundColor)

    }
    .alignItems(this.horizontalAlign == PieChatMessageBubbleHorizontalAlign.LEFT ? HorizontalAlign.Start : HorizontalAlign.End)
  }

  build() {
    Row() {
      if (this.horizontalAlign == PieChatMessageBubbleHorizontalAlign.LEFT) {
        PieIcon({ src: this.avatar })
          .margin(this.radius)
      }
      Column() {
        this.customMessageSenderBuilder(this.messageObject)
        this.customMessageBodyBuilder(this.messageObject)
        this.customMessageDateBuilder(this.messageObject)
      }

      if (this.horizontalAlign == PieChatMessageBubbleHorizontalAlign.RIGHT) {
        PieIcon({ src: this.avatar })
          .margin(this.radius)
      }
    }
    .width(this.extendWidth ? '100%' : undefined)
    .margin(this.radius / 2)
    .alignItems(this.verticalAlign == PieChatMessageBubbleVerticalAlign.TOP ? VerticalAlign.Top : VerticalAlign.Bottom)
    .justifyContent(this.horizontalAlign == PieChatMessageBubbleHorizontalAlign.RIGHT ? FlexAlign.End : FlexAlign.Start)
  }
}