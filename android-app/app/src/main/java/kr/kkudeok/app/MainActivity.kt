package kr.kkudeok.app

import android.nfc.NfcAdapter
import android.nfc.Tag
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.viewModels
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import kr.kkudeok.app.ui.K
import kr.kkudeok.app.ui.KkudeokTheme
import kr.kkudeok.app.ui.screens.*

class MainActivity : ComponentActivity(), NfcAdapter.ReaderCallback {
    private val vm: AppViewModel by viewModels()
    private var nfc: NfcAdapter? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // 증빙·개인정보 화면이 최근 앱 미리보기·화면 캡처에 남지 않도록
        window.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
        nfc = NfcAdapter.getDefaultAdapter(this)
        setContent {
            KkudeokTheme {
                Box(Modifier.fillMaxSize()) {
                    AppNav(vm)
                    ToastHost(vm)
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        vm.nfcState = when { nfc == null -> "unsupported"; nfc?.isEnabled == false -> "off"; else -> "on" }
        // 실제 Android NFC: 등록한 테스트 태그 UID만 서버가 받아들입니다(공단 인증 아님).
        try {
            nfc?.enableReaderMode(this, this,
                NfcAdapter.FLAG_READER_NFC_A or NfcAdapter.FLAG_READER_NFC_B or NfcAdapter.FLAG_READER_NFC_F or
                    NfcAdapter.FLAG_READER_NFC_V or NfcAdapter.FLAG_READER_SKIP_NDEF_CHECK, null)
        } catch (e: Exception) { /* NFC 꺼짐·권한 오류: 화면에서 안내하고 시연 경로 제공 */ }
    }

    override fun onPause() {
        super.onPause()
        try { nfc?.disableReaderMode(this) } catch (e: Exception) {}
    }

    override fun onTagDiscovered(tag: Tag) {
        // 읽힌 바이트 순서 그대로(앞자리 0 보존). 서버와 같은 정규화 규칙(NfcUid)을 씁니다.
        val uid = kr.kkudeok.app.logic.NfcUid.fromBytes(tag.id)
        runOnUiThread { vm.onNfcTag(uid) }
    }
}

@Composable
fun AppNav(vm: AppViewModel) {
    BackHandler(enabled = vm.stack.size > 1) { vm.back() }
    val view = androidx.compose.ui.platform.LocalView.current
    LaunchedEffect(vm.hapticTick) {
        if (vm.hapticTick > 0) view.performHapticFeedback(
            if (android.os.Build.VERSION.SDK_INT >= 30) android.view.HapticFeedbackConstants.CONFIRM else android.view.HapticFeedbackConstants.LONG_PRESS)
    }
    when (val s = vm.current) {
        Screen.Login -> LoginScreen(vm)
        Screen.Today -> TodayScreen(vm)
        Screen.Outbox -> OutboxScreen(vm)
        is Screen.TagRegister -> TagRegisterScreen(vm, s.clientId, s.clientName)
        is Screen.StartTag -> StartTagScreen(vm, s.visitId)
        is Screen.Handover -> HandoverScreen(vm, s.visitId)
        is Screen.Visit -> VisitScreen(vm, s.visitId, s.tab)
        is Screen.Inquiry -> InquiryScreen(vm, s.visitId)
        is Screen.ProgramSearch -> ProgramSearchScreen(vm, s.visitId)
        is Screen.AppExplain -> AppExplainScreen(vm, s.key)
        is Screen.AppAudio -> AppAudioScreen(vm, s.key)
        is Screen.AppVideoConsent -> AppVideoConsentScreen(vm, s.key)
        is Screen.AppRecord -> AppRecordScreen(vm, s.key)
        is Screen.AppReview -> AppReviewScreen(vm, s.key)
        is Screen.AppResult -> AppResultScreen(vm, s.key)
        is Screen.Recheck -> RecheckScreen(vm, s.visitId, s.key)
        is Screen.ConsentMgmt -> ConsentMgmtScreen(vm, s.visitId)
        is Screen.EndFlow -> EndFlowScreen(vm, s.visitId)
        is Screen.Docs -> DocsScreen(vm, s.visitId, s.target, s.title)
        is Screen.Guardian -> GuardianScreen(vm, s.visitId, s.target, s.title)
    }
}

@Composable
fun BoxScope.ToastHost(vm: AppViewModel) {
    val t = vm.toast
    LaunchedEffect(t) { if (t != null) { delay(4500); if (vm.toast == t) vm.toast = null } }
    if (t != null) {
        Text(t, color = Color.White, fontSize = 17.sp,
            modifier = Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(16.dp).fillMaxWidth()
                .background(K.Dark, RoundedCornerShape(18.dp)).padding(16.dp))
    }
}
