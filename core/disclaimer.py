import os
import sys

from core.config import app_dir
from core.i18n import _current_lang

DEFAULT_DISCLAIMER_VI = """TUYÊN BỐ MIỄN TRỪ TRÁCH NHIỆM

Phần mềm Easy Remote Desktop được cung cấp hoàn toàn miễn phí, dưới dạng "như hiện có" (AS IS) và "kèm mọi lỗi", nhằm hỗ trợ truy cập máy tính từ xa khi người dùng đã được phép. Tác giả không bảo đảm phần mềm không có lỗi, hoạt động liên tục, phù hợp một mục đích cụ thể, hay không bị phần mềm diệt virus cảnh báo nhầm.

Trong mọi trường hợp, tác giả không chịu trách nhiệm đối với thiệt hại trực tiếp, gián tiếp, ngẫu nhiên, đặc biệt hay hệ quả (bao gồm mất dữ liệu, gián đoạn công việc, hỏng hóc thiết bị, tổn thất lợi nhuận, khiếu nại của bên thứ ba) phát sinh từ việc tải, cài đặt, phân phối hoặc sử dụng phần mềm — kể cả khi đã được thông báo về khả năng thiệt hại. Người dùng tự chịu mọi rủi ro.

SỬ DỤNG HỢP PHÁP VÀ CÓ SỰ ĐỒNG Ý

Đây không phải công cụ theo dõi, giám sát lén hay xâm nhập trái phép. Người dùng chỉ được cài đặt và kết nối tới thiết bị (máy tính, điện thoại hoặc thiết bị khác) khi:
- là chủ sở hữu / người quản trị hợp pháp của thiết bị đó, hoặc
- đã có sự đồng ý rõ ràng, tự nguyện của chủ thiết bị / người dùng thiết bị.

Nghiêm cấm dùng phần mềm để: theo dõi người khác khi họ không biết hoặc không đồng ý; cài lén; chiếm quyền điều khiển; thu thập dữ liệu, hình ảnh, âm thanh hoặc thông tin cá nhân trái phép; hoặc bất kỳ hành vi nào trái pháp luật (tại Việt Nam gồm các quy định về bí mật đời tư, an ninh mạng và xâm nhập trái phép hệ thống thông tin).

Mọi hành vi lạm dụng do người dùng thực hiện. Tác giả không khuyến khích, không hỗ trợ và không chịu trách nhiệm dân sự hay hình sự đối với việc sử dụng trái phép. Người dùng có trách nhiệm tuân thủ pháp luật nơi mình hoạt động.

Việc tải, cài đặt hoặc sử dụng phần mềm được hiểu là bạn đã đọc, hiểu và chấp nhận toàn bộ tuyên bố này. Nếu không đồng ý, hãy hủy cài đặt và ngừng sử dụng."""

DEFAULT_DISCLAIMER_EN = """DISCLAIMER

Easy Remote Desktop is provided free of charge, "AS IS" and "WITH ALL FAULTS", to help with remote computer access only when the user is authorized. The author makes no warranty that the software is error-free, uninterrupted, fit for a particular purpose, or free of false antivirus alerts.

In no event shall the author be liable for any direct, indirect, incidental, special, or consequential damages (including data loss, business interruption, hardware damage, lost profits, or third-party claims) arising from downloading, installing, distributing, or using this software — even if advised of the possibility of such damages. Use is at your own risk.

LAWFUL USE AND CONSENT

This is not a covert surveillance, stalking, or unauthorized-access tool. You may install and connect only to a device (computer, phone, or other equipment) if you:
- are the lawful owner or administrator of that device, or
- have clear, voluntary consent from the device owner / user.

It is prohibited to use this software to: monitor others without their knowledge or consent; install it secretly; take control without authorization; collect data, images, audio, or personal information unlawfully; or otherwise violate applicable law (including privacy, cybersecurity, and unauthorized system-access rules).

Any misuse is solely the user's responsibility. The author does not condone, support, or accept civil or criminal liability for unlawful use. You must comply with the laws of the place where you operate.

Downloading, installing, or using this software means you have read, understood, and accepted this disclaimer. If you do not agree, cancel installation and stop using the software."""


def _candidate_paths(filename):
    paths = [
        os.path.join(app_dir, filename),
        os.path.join(app_dir, "app_internal", filename),
    ]
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    paths.append(os.path.join(here, filename))
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        paths.append(os.path.join(sys._MEIPASS, filename))
    return paths


def load_disclaimer_text(lang=None):
    lang = (lang or _current_lang or "vi").lower()
    filename = "disclaimer_en.txt" if lang != "vi" else "disclaimer_vi.txt"
    for path in _candidate_paths(filename):
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8-sig") as f:
                    text = f.read().strip()
                if text:
                    return text
        except Exception:
            continue
    if filename == "disclaimer_en.txt":
        for path in _candidate_paths("disclaimer_vi.txt"):
            try:
                if os.path.exists(path):
                    with open(path, "r", encoding="utf-8-sig") as f:
                        text = f.read().strip()
                    if text:
                        return text
            except Exception:
                continue
        return DEFAULT_DISCLAIMER_EN
    return DEFAULT_DISCLAIMER_VI
