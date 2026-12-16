from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from checkpoint import InventoryBlocks
from source_ranges import RevisionSizeMismatch
from transfer_pause import pause, restore
from document_import import ImportFailure


class TransferPauseTests(TestCase):
    def setUp(self):
        size=patch.multiple("transfer_pause",BLOCK=4)
        size.start()
        self.addCleanup(size.stop)
        unit=patch.multiple("checkpoint",BLOCK=4)
        unit.start()
        self.addCleanup(unit.stop)
        self.row=dict(id="file",etag="original",versions=[dict(bytes=15)])
        self.child=SimpleNamespace(job="private",state=dict(phase="preparing",package="group",sync="current",
            versionmode="current",trustImport=True,sourcesite="site",sourcedrive="drive",
            sourceitem="file",sourceetag="original"))
        self.blob=Mock()
        self.reader=InventoryBlocks(self.blob,Mock())
        self.reader.write(b"abcdefghij")
        self.error=RevisionSizeMismatch(before_content=False,observation=dict(
            reason="short",received=10,complete=0,expected=15))
        self.blocks=[SimpleNamespace(id=f"{i:016x}",size=4) for i in [0,4]]
        self.blob.get_block_list.return_value=([],self.blocks)

    def test_only_complete_blocks_are_reused_without_committing_the_temporary_blob(self):
        record=pause(self.child,self.row,self.reader,self.error)
        self.assertEqual(record["offset"],8)
        resumed=InventoryBlocks(self.blob,Mock())
        restore(self.child,self.row,resumed,record)
        self.assertEqual(resumed.source_start,8)
        self.assertEqual(resumed.source_used,1)
        resumed.write(b"ijklmno")
        resumed.finish()
        self.assertEqual([c.kwargs["block_id"] for c in self.blob.stage_block.call_args_list],
                         [f"{i:016x}" for i in (0,4,8,12)])
        self.assertEqual(b"".join(c.kwargs["data"] for c in self.blob.stage_block.call_args_list),b"abcdefghijklmno")
        self.assertIsNone(pause(self.child,self.row,resumed,self.error))
        self.blob.commit_block_list.assert_not_called()

    def test_partial_or_ambiguous_block_sets_never_resume(self):
        record=pause(self.child,self.row,self.reader,self.error)
        for blocks in ([], self.blocks[1:], self.blocks*2,
                       [self.blocks[0],SimpleNamespace(id=f"{4:016x}",size=3)]):
            self.blob.get_block_list.return_value=([],blocks)
            resumed=InventoryBlocks(self.blob,Mock())
            with self.assertRaises(RevisionSizeMismatch):
                restore(self.child,self.row,resumed,record)
            self.assertEqual(resumed.offset,0)
        self.blob.commit_block_list.assert_not_called()

    def test_deferred_read_is_pinned_to_the_initial_file_etag_and_child(self):
        record=pause(self.child,self.row,self.reader,self.error)
        for key in ("child","site","drive","package","item","etag","size","used"):
            with self.assertRaisesRegex(ImportFailure,"InvalidPackageStage"):
                restore(self.child,self.row,InventoryBlocks(self.blob,Mock()),dict(record,**{key:"other"}))
        for offset in (-1,3,True,16):
            with self.assertRaisesRegex(ValueError,"Invalid source checkpoint"):
                restore(self.child,self.row,InventoryBlocks(self.blob,Mock()),dict(record,offset=offset))
        self.blob.get_block_list.assert_not_called()
        for change in (dict(trustImport=False),dict(sync="history"),dict(phase="failed"),dict(phase="verified")):
            with patch.dict(self.child.state,change):
                self.assertIsNone(pause(self.child,self.row,self.reader,self.error))
