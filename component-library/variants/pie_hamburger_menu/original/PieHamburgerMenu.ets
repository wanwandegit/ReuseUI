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
import { PieHamburgerMenuController } from '../../controller/PieMenuCcontroller';
import { PieMenuNode } from '../../types/PieMenuNode';
import { PieColor } from '../../types/PieColor';


@Component
export struct PieHamburgerMenu {
  @State @Watch('onExpandFlagChanged') expandFlag: boolean = false;
  @StorageProp('PIE_TEXT_COLOR') mTextColor: string = PieColor.Text.toHex();
  @StorageProp('PIE_BACKGROUND_COLOR') mBackgroundColor: string = PieColor.Background.toHex();
  @State mMenuWidth: number = 0;
  @BuilderParam customMenuBuilder: (node: PieMenuNode, index: number) => void = this.Menu;
  @BuilderParam customSubMenuBuilder: (nodes: PieMenuNode[]) => void = this.subMenu;
  private hamburgerIcon: ResourceStr = $r('sys.media.ohos_ic_public_more');
  private menuStruct: PieMenuNode[] = [];
  private controller?: PieHamburgerMenuController;
  private fontSize: number = 12;
  private menuSpace: number | string = 4;
  private radius: Length = 4;

  setMenu(nodes: PieMenuNode[]) {
    this.menuStruct = nodes;
  }

  setIcon(icon: ResourceStr): void {
    this.hamburgerIcon = icon;
  }

  onExpandFlagChanged() {
    if (this.expandFlag) {
      animateTo({ curve: Curve.EaseOut, duration: 200 }, () => {
        this.mMenuWidth = -1;
      })
    } else {
      animateTo({ curve: Curve.EaseOut, duration: 200 }, () => {
        this.mMenuWidth = 0;
      })
    }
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

  aboutToAppear() {
    if (this.controller) {
      this.controller.expand = this.expand.bind(this);
      this.controller.retract = this.retract.bind(this);
      this.controller.toggle = this.toggle.bind(this);
      this.controller.setMenu = this.setMenu.bind(this);
      this.controller.setHamburgerIcon = this.setIcon.bind(this);
    }
  }

  build() {
    Column() {
      Row({ space: this.menuSpace }) {
        Button({ type: ButtonType.Normal }) {
          Image(this.hamburgerIcon)
            .width(this.fontSize)
            .height(this.fontSize)
        }
        .padding(8)
        .borderRadius(this.radius)
        .backgroundColor(this.mBackgroundColor)
        .onClick(() => {
          this.toggle()
        })


        if (this.expandFlag) {
          Row() {
            ForEach(this.menuStruct, (menu: PieMenuNode, index: number) => {
              this.customMenuBuilder(menu, index)
            })
          }
          .constraintSize({
            maxWidth: this.mMenuWidth
          })
        }
      }
    }
  }

  expand() {
    this.expandFlag = true;
    this.onStateChanged.call(this, this.expandFlag);
  }

  retract() {
    this.expandFlag = false;
    this.onStateChanged.call(this, this.expandFlag);
  }

  toggle() {
    this.expandFlag = !this.expandFlag;
    this.onStateChanged.call(this, this.expandFlag);
  }

  private onStateChanged: (extracted: boolean) => void = () => {
  };
}