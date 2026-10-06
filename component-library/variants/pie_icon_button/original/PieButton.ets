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
import { PieFontSize } from '../../constants/PieFontStyle';
import { PieRadius } from '../../constants/PieRadius';
import { PieColor } from '../../types/PieColor';

export enum PieIconButtonAlign {
  Horizontal,
  Vertical
}

@Component
export struct PieIconButton {
  @Prop radius: number = 4;
  @StorageProp('PIE_TEXT_COLOR') mTextColor: string = PieColor.Text.toHex();
  @Prop alignMode: PieIconButtonAlign = PieIconButtonAlign.Vertical;
  @StorageProp('PIE_BACKGROUND_COLOR') mBackgroundColor: string = PieColor.Background.toHex();
  @Prop iconSize: number = 24;
  @Prop descriptionSize: number = PieFontSize.Small;
  @Prop stateEffect: boolean = true;
  private icon: ResourceStr;
  private iconColor: ResourceColor;
  private description: ResourceStr = '';
  private customBackgroundColor: ResourceColor = this.mBackgroundColor;
  private customTextColor: ResourceColor = this.mTextColor;
  private mPadding: Length | Padding = 4;
  private callback: (e: ClickEvent) => void;
  private hovered: (isHover: boolean, e: HoverEvent) => void;

  build() {
    Button({ type: ButtonType.Normal }) {
      if (this.alignMode == PieIconButtonAlign.Vertical) {
        Column({ space: 4 }) {
          Image(this.icon)
            .size({ width: this.iconSize, height: this.iconSize })
            .fillColor(this.iconColor)
          Text(this.description)
            .fontSize(this.descriptionSize)
            .fontColor(this.customTextColor)
        }
      } else {
        Row({ space: 4 }) {
          Image(this.icon)
            .size({ width: this.iconSize, height: this.iconSize })
            .fillColor(this.iconColor)
          Text(this.description)
            .fontSize(this.descriptionSize)
            .fontColor(this.customTextColor)
        }
      }
    }
    .backgroundColor(this.customBackgroundColor)
    .padding(this.mPadding)
    .stateEffect(this.stateEffect && this.callback != undefined)
    .borderRadius(PieRadius.Mini)
    .onClick((e) => {
      if (this.callback) {
        this.callback.call(this, e);
      }
    })
    .onHover((isHover, e) => {
      if (this.hovered) {
        this.hovered.call(this, isHover, e);
      }
    })
  }
}