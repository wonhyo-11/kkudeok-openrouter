package kr.kkudeok.app.data

import java.io.File

/**
 * 민감한 증빙(설명 녹음·연속 영상·신청서 서명·전자 신청 내역)은
 * 앱 전용 noBackupFilesDir/evidence/<신청키>/ 에서만 임시 처리합니다.
 * 갤러리(MediaStore)·공유 저장소·클라우드 백업으로 내보내지 않습니다.
 */
class EvidenceStore(noBackupDir: File) {
    val root = File(noBackupDir, "evidence")

    fun dir(key: String): File = File(root, safe(key)).also { it.mkdirs() }
    fun audio(key: String) = File(dir(key), "explanation.m4a")
    fun video(key: String) = File(dir(key), "consent.mp4")
    fun signature(key: String) = File(dir(key), "signature.png")
    fun form(key: String) = File(dir(key), "form.json")

    fun deleteVideo(key: String) { video(key).delete() }
    fun deleteAll(key: String) { File(root, safe(key)).deleteRecursively() }

    /** 앱 시작 때 진행 중이 아닌 신청의 잔여 파일을 모두 지웁니다. */
    fun sweep(activeKeys: Set<String>): Int {
        var n = 0
        root.listFiles()?.forEach { d ->
            if (d.name !in activeKeys.map(::safe)) { d.deleteRecursively(); n++ }
        }
        return n
    }

    private fun safe(k: String) = k.replace(Regex("[^A-Za-z0-9_-]"), "_")
}
