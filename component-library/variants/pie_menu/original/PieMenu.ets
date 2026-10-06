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
import { PieMenuController } from '../../controller/PieMenuCcontroller';
import { PieColor } from '../../types/PieColor';
import { PieMenuNode } from '../../types/PieMenuNode';

@Component
export struct PieMenu {
  @StorageProp('PIE_TEXT_COLOR') mTextColor: string = PieColor.Text.toHex();
  @StorageProp('PIE_BACKGROUND_COLOR') mBackgroundColor: string = PieColor.Background.toHex();
  @BuilderParam customMenuBuilder: (node: PieMenuNode, index: number) => void = this.Menu;
  @BuilderParam customSubMenuBuilder: (nodes: PieMenuNode[]) => void = this.subMenu;
  private fontSize: number = 12;
  private radius: Length = 4;
  private menuSpace: number | string = 4;
  private controller: PieMenuController;
  private menuStruct: PieMenuNode[] = [];

  setMenu(src: PieMenuNode[]) {
    this.menuStruct = src;
  }

  aboutToAppear() {
    if (this.controller) {
      this.controller.setMenu = this.setMenu.bind(this);
    }
  }

  @Builder
  subMenu(nodes: PieMenuNode[]) {
    Menu() {
      ForEach(nodes, (node: PieMenuNode) => {
        MenuItem({
          startIcon: node.startIcon,
          content: node.content,
          endIcon: node.endIcon ?? node.subMenu ? $r('sys.media.ohos_ic_public_arrow_right') : undefined,
          labelInfo: node.labelInfo,
          builder: node.subMenu && node.subMenu.length > 0 ? (): void => this.customSubMenuBuilder(node.subMenu) : (): void => {
          }
        })
          .borderRadius(this.radius)
          .contentFont({ size: this.fontSize })
          .onClick((e: ClickEvent) => {
            if (node.onClick) {
              node.onClick.call(this, e);
            }
          })
      })
    }
    .radius({
      topLeft: this.radius,
      topRight: this.radius,
      bottomLeft: this.radius,
      bottomRight: this.radius
    })
    .borderRadius(this.radius)
  }

  @Builder
  Menu(node: PieMenuNode, index: number) {
    Button({ type: ButtonType.Normal }) {
      Text(node.content)
        .fontSize(this.fontSize)
        .fontColor(this.mTextColor)
    }
    .padding(6)
    .onClick((e) => {
      if (node.onClick) {
        node.onClick.call(this, index, e);
      }
    })
    .borderRadius(this.radius)
    .bindMenu(this.subMenu(node.subMenu))
    .borderRadius(this.radius)
    .backgroundColor(this.mBackgroundColor)
  }

  build() {
    Row({ space: this.menuSpace }) {
      ForEach(this.menuStruct, (menu: PieMenuNode, index: number) => {
        this.customMenuBuilder(menu, index)
      })
    }
  }
}